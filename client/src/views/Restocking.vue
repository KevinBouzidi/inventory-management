<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div v-if="loading" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="error" class="error">{{ error }}</div>
    <div v-else>
      <div v-if="successMessage" class="success-banner" role="status">{{ successMessage }}</div>
      <div v-if="submitError" class="error" role="alert">{{ submitError }}</div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.budget') }}</h3>
          <span class="budget-value">{{ money(budget) }}</span>
        </div>
        <input
          v-model.number="budget"
          type="range"
          class="budget-slider"
          min="0"
          :max="maxBudget"
          :step="STEP"
          :disabled="maxBudget === 0"
          :aria-label="t('restocking.budget')"
        />
        <div class="slider-scale">
          <span>{{ money(0) }}</span>
          <span>{{ t('restocking.budgetMax') }}: {{ money(maxBudget) }}</span>
        </div>
      </div>

      <div class="stats-grid">
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.totalCost') }}</div>
          <div class="stat-value">{{ money(totalCost) }}</div>
        </div>
        <div class="stat-card success">
          <div class="stat-label">{{ t('restocking.budgetRemaining') }}</div>
          <div class="stat-value">{{ money(budgetRemaining) }}</div>
        </div>
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.leadTime') }}</div>
          <div class="stat-value">{{ recommendations.length ? t('restocking.days', { days: overallLeadTime }) : '-' }}</div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.recommendations') }} ({{ recommendations.length }})</h3>
          <button
            class="place-order-btn"
            :disabled="recommendations.length === 0 || submitting"
            @click="placeOrder"
          >
            {{ submitting ? t('restocking.submitting') : t('restocking.placeOrder') }}
          </button>
        </div>

        <div v-if="shortfallItems.length === 0" class="empty">{{ t('restocking.noShortfall') }}</div>
        <div v-else-if="recommendations.length === 0" class="empty">{{ t('restocking.noRecommendations') }}</div>
        <div v-else class="table-container">
          <table>
            <thead>
              <tr>
                <th>{{ t('restocking.table.item') }}</th>
                <th>{{ t('restocking.table.sku') }}</th>
                <th class="num">{{ t('restocking.table.forecast') }}</th>
                <th class="num">{{ t('restocking.table.onHand') }}</th>
                <th class="num">{{ t('restocking.table.shortfall') }}</th>
                <th class="num">{{ t('restocking.table.quantity') }}</th>
                <th>{{ t('restocking.table.fill') }}</th>
                <th class="num">{{ t('restocking.table.unitCost') }}</th>
                <th class="num">{{ t('restocking.table.lineCost') }}</th>
                <th class="num">{{ t('restocking.table.leadTime') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="line in recommendations" :key="line.key">
                <td>{{ translateProductName(line.name) }}</td>
                <td><strong>{{ line.sku }}</strong></td>
                <td class="num">{{ line.forecast }}</td>
                <td class="num">{{ line.onHand }}</td>
                <td class="num">{{ line.shortfall }}</td>
                <td class="num"><strong>{{ line.quantity }}</strong></td>
                <td>
                  <span :class="['badge', line.partial ? 'warning' : 'success']">
                    {{ line.partial ? t('restocking.partial') : t('restocking.full') }}
                  </span>
                </td>
                <td class="num">{{ money(line.unitCost, true) }}</td>
                <td class="num">{{ money(line.lineCost) }}</td>
                <td class="num">{{ line.leadTime }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import { ref, computed, watch, onMounted } from 'vue'
import { api } from '../api'
import { useFilters } from '../composables/useFilters'
import { useI18n } from '../composables/useI18n'
import { formatCurrency, formatCurrencyWithDecimals } from '../utils/currency'

// Slider granularity in USD
const STEP = 100

export default {
  name: 'Restocking',
  setup() {
    const { t, currentCurrency, translateProductName } = useI18n()
    const { selectedLocation, selectedCategory } = useFilters()

    const loading = ref(true)
    const error = ref(null)
    const forecasts = ref([])
    const budget = ref(0)
    const submitting = ref(false)
    const submitError = ref(null)
    const successMessage = ref(null)
    // Set once the default budget has been applied so later data reloads keep the user's choice
    let budgetInitialised = false

    // Budget is held in USD; convert only for display
    const money = (amount, decimals = false) =>
      decimals
        ? formatCurrencyWithDecimals(amount, currentCurrency.value, 2)
        : formatCurrency(amount, currentCurrency.value)

    // Global filters applied client-side (the demand endpoint takes no params).
    // Category casing differs between filter values ('actuators') and data ('Actuators').
    const filteredForecasts = computed(() => {
      return forecasts.value.filter(item => {
        if (selectedLocation.value !== 'all' && item.warehouse !== selectedLocation.value) return false
        if (selectedCategory.value !== 'all' &&
            String(item.category || '').toLowerCase() !== selectedCategory.value.toLowerCase()) return false
        return true
      })
    })

    // Items needing stock, largest shortfall first (greedy priority)
    const shortfallItems = computed(() => {
      return filteredForecasts.value
        .map(item => ({
          item,
          shortfall: Math.max(0, (item.forecasted_demand || 0) - (item.quantity_on_hand || 0))
        }))
        .filter(entry => entry.shortfall > 0)
        .sort((a, b) => b.shortfall - a.shortfall)
    })

    // Cost of fully restocking, rounded up to the slider step so the max is reachable
    const maxBudget = computed(() => {
      const total = shortfallItems.value.reduce(
        (sum, { item, shortfall }) => sum + shortfall * (item.unit_cost || 0), 0)
      return Math.ceil(total / STEP) * STEP
    })

    // Keep budget within [0, max] when filters or data change
    watch(maxBudget, (max, oldMax) => {
      if (!budgetInitialised) {
        if (forecasts.value.length === 0) return
        budget.value = Math.round(max / 2 / STEP) * STEP
        budgetInitialised = true
      } else if (budget.value > max) {
        budget.value = max
      } else if (oldMax === 0 && budget.value === 0) {
        // Filters moved from an empty set to a non-empty one: restore a sensible default
        budget.value = Math.round(max / 2 / STEP) * STEP
      }
    })

    // Greedy fill: walk by shortfall desc, buy in full if affordable else as many units as fit
    const recommendations = computed(() => {
      let remaining = Number(budget.value) || 0
      const lines = []
      for (const { item, shortfall } of shortfallItems.value) {
        const unitCost = item.unit_cost || 0
        if (unitCost <= 0) continue
        let quantity = 0
        if (shortfall * unitCost <= remaining) {
          quantity = shortfall
        } else {
          quantity = Math.floor(remaining / unitCost)
        }
        if (quantity <= 0) continue
        const lineCost = quantity * unitCost
        remaining -= lineCost
        lines.push({
          key: `${item.item_sku}|${item.warehouse}`,
          sku: item.item_sku,
          name: item.item_name,
          forecast: item.forecasted_demand,
          onHand: item.quantity_on_hand,
          shortfall,
          quantity,
          partial: quantity < shortfall,
          unitCost,
          lineCost,
          leadTime: item.lead_time_days || 0
        })
      }
      return lines
    })

    const totalCost = computed(() => recommendations.value.reduce((s, l) => s + l.lineCost, 0))
    const budgetRemaining = computed(() => Math.max(0, (Number(budget.value) || 0) - totalCost.value))
    const overallLeadTime = computed(() =>
      recommendations.value.reduce((m, l) => Math.max(m, l.leadTime), 0))

    const loadData = async () => {
      try {
        loading.value = true
        error.value = null
        forecasts.value = await api.getDemandForecasts()
      } catch (err) {
        error.value = t('restocking.loadError') + ': ' + err.message
      } finally {
        loading.value = false
      }
      // Data arrived while maxBudget may be unchanged (0 -> 0 never fires the watcher); apply default now
      if (!budgetInitialised && forecasts.value.length > 0) {
        budget.value = Math.round(maxBudget.value / 2 / STEP) * STEP
        budgetInitialised = true
      }
    }

    const placeOrder = async () => {
      if (recommendations.value.length === 0 || submitting.value) return
      submitting.value = true
      submitError.value = null
      successMessage.value = null
      try {
        const result = await api.createRestockOrder({
          budget: Number(budget.value),
          items: recommendations.value.map(l => ({ sku: l.sku, quantity: l.quantity }))
        })
        successMessage.value = t('restocking.success', {
          orderNumber: result?.order_number ?? '',
          days: result?.lead_time_days ?? overallLeadTime.value
        })
        // Refresh stock levels so shortfalls reflect the submitted order
        await loadData()
      } catch (err) {
        submitError.value = err.response?.data?.detail || t('restocking.submitError')
      } finally {
        submitting.value = false
      }
    }

    onMounted(loadData)

    return {
      t,
      STEP,
      loading,
      error,
      budget,
      maxBudget,
      shortfallItems,
      recommendations,
      totalCost,
      budgetRemaining,
      overallLeadTime,
      submitting,
      submitError,
      successMessage,
      money,
      placeOrder,
      translateProductName
    }
  }
}
</script>

<style scoped>
.budget-value {
  font-size: 1.5rem;
  font-weight: 700;
  color: #0f172a;
  letter-spacing: -0.025em;
}

.budget-slider {
  width: 100%;
  accent-color: #2563eb;
}

.slider-scale {
  display: flex;
  justify-content: space-between;
  margin-top: 0.5rem;
  font-size: 0.813rem;
  color: #64748b;
}

.num {
  text-align: right;
}

.place-order-btn {
  padding: 0.5rem 1.25rem;
  background: #0f172a;
  color: #ffffff;
  border: none;
  border-radius: 6px;
  font-size: 0.875rem;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.2s ease;
}

.place-order-btn:hover:not(:disabled) {
  background: #1e293b;
}

.place-order-btn:disabled {
  background: #cbd5e1;
  cursor: not-allowed;
}

.success-banner {
  background: #ecfdf5;
  border: 1px solid #a7f3d0;
  color: #065f46;
  padding: 1rem;
  border-radius: 8px;
  margin-bottom: 1rem;
  font-size: 0.938rem;
}

.empty {
  padding: 2rem;
  text-align: center;
  color: #64748b;
  font-size: 0.938rem;
}
</style>
