<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'
import { formatCurrencyWithDecimals } from '../utils/currency'

const { t, currentCurrency, currentLocale } = useI18n()

const SLIDER_STEP = 50
const DEBOUNCE_MS = 200

const maxBudget = ref(0)
// Selected budget updates immediately; API calls are debounced behind it
const budget = ref(0)
const recommendations = ref(null)
const loading = ref(true)
const refreshing = ref(false)
const error = ref(null)

const confirming = ref(false)
const submitting = ref(false)
const submitError = ref(null)
const placedOrder = ref(null)

let debounceTimer = null
const debouncePending = ref(false)
// Incremented per request so a slow, older response never overwrites a newer one
let requestId = 0

const items = computed(() => recommendations.value?.items ?? [])
const totalCost = computed(() => recommendations.value?.total_cost ?? 0)
const remaining = computed(() => recommendations.value?.remaining_budget ?? budget.value)

// max_budget is rarely a multiple of the step, and browsers cannot select a
// value past the last step, so round the slider max up and clamp on input.
const sliderMax = computed(() => Math.ceil(maxBudget.value / SLIDER_STEP) * SLIDER_STEP)

const money = (amount) => formatCurrencyWithDecimals(amount ?? 0, currentCurrency.value, 2)

const formatDate = (iso) => {
  const date = new Date(iso)
  if (isNaN(date.getTime())) return ''
  return date.toLocaleDateString(currentLocale.value === 'ja' ? 'ja-JP' : 'en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric'
  })
}

const trendLabel = (trend) => {
  const key = `trends.${trend}`
  const label = t(key)
  return label === key ? trend : label
}

const fetchRecommendations = async (requestedBudget) => {
  const id = ++requestId
  refreshing.value = true
  try {
    const data = await api.getRestockRecommendations(requestedBudget)
    if (id !== requestId) return
    recommendations.value = data
    error.value = null
    return data
  } catch (err) {
    if (id !== requestId) return
    error.value = t('restocking.loadError')
    console.error('Restocking load error:', err)
  } finally {
    if (id === requestId) refreshing.value = false
  }
}

const loadInitial = async () => {
  loading.value = true
  // No budget: the API returns max_budget and its default budget
  const data = await fetchRecommendations()
  if (data) {
    maxBudget.value = data.max_budget
    budget.value = data.budget
  }
  loading.value = false
}

const onBudgetInput = (event) => {
  budget.value = Math.min(Number(event.target.value), maxBudget.value)
  // A changed budget invalidates any pending confirmation and prior success message
  confirming.value = false
  placedOrder.value = null
  submitError.value = null
  debouncePending.value = true
  clearTimeout(debounceTimer)
  // Only the newest timer may clear the pending flag. An older timer whose
  // fetch finishes late would otherwise re-enable Place Order for a stale plan.
  const timer = setTimeout(async () => {
    await fetchRecommendations(budget.value)
    if (debounceTimer === timer) debouncePending.value = false
  }, DEBOUNCE_MS)
  debounceTimer = timer
}

const canPlaceOrder = computed(() =>
  items.value.length > 0 && !submitting.value && !refreshing.value && !debouncePending.value
)

const submitOrder = async () => {
  submitting.value = true
  submitError.value = null
  try {
    placedOrder.value = await api.createRestockOrder(
      items.value.map(item => ({ item_sku: item.item_sku, quantity: item.quantity }))
    )
    confirming.value = false
    // The new order counts against each item's demand, so the plan and the
    // slider's max both shrink. Refetch, then clamp the budget to the new max.
    const data = await fetchRecommendations(budget.value)
    if (data) {
      maxBudget.value = data.max_budget
      if (budget.value > data.max_budget) {
        budget.value = data.max_budget
        await fetchRecommendations(budget.value)
      }
    }
  } catch (err) {
    submitError.value = t('restocking.submitError')
    console.error('Restocking order error:', err)
  } finally {
    submitting.value = false
  }
}

onMounted(loadInitial)
onBeforeUnmount(() => clearTimeout(debounceTimer))
</script>

<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div v-if="loading" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="error && !recommendations" class="error">{{ error }}</div>
    <div v-else>
      <div class="card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.budgetTitle') }}</h3>
        </div>
        <div class="budget-layout">
          <div class="budget-main">
            <div class="stat-label">{{ t('restocking.selectedBudget') }}</div>
            <div class="budget-value">{{ money(budget) }}</div>
            <input
              class="budget-slider"
              type="range"
              min="0"
              :max="sliderMax"
              :step="SLIDER_STEP"
              :value="budget"
              :disabled="submitting"
              :aria-label="t('restocking.budgetSlider')"
              :style="{ '--fill': sliderMax ? (budget / sliderMax * 100) + '%' : '0%' }"
              @input="onBudgetInput"
            />
            <div class="slider-scale">
              <span>{{ money(0) }}</span>
              <span>{{ money(maxBudget) }}</span>
            </div>
          </div>
          <div class="budget-figures">
            <div class="stat-card info">
              <div class="stat-label">{{ t('restocking.plannedSpend') }}</div>
              <div class="figure-value">{{ money(totalCost) }}</div>
            </div>
            <div class="stat-card success">
              <div class="stat-label">{{ t('restocking.remaining') }}</div>
              <div class="figure-value">{{ money(remaining) }}</div>
            </div>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">
            {{ t('restocking.recommendationsTitle') }} ({{ items.length }})
          </h3>
          <button
            type="button"
            class="btn-primary"
            :disabled="!canPlaceOrder"
            @click="confirming = true"
          >
            {{ submitting ? t('restocking.submitting') : t('restocking.placeOrder') }}
          </button>
        </div>

        <div v-if="error" class="error">{{ error }}</div>

        <div v-if="placedOrder" class="notice success" role="status">
          <div>
            <strong>{{ t('restocking.successTitle') }}</strong>
            {{ t('restocking.successMessage', {
              orderNumber: placedOrder.order_number,
              date: formatDate(placedOrder.expected_delivery)
            }) }}
          </div>
          <router-link to="/orders" class="notice-link">{{ t('restocking.viewOrders') }}</router-link>
        </div>

        <div v-if="submitError" class="error" role="alert">{{ submitError }}</div>

        <div v-if="confirming" class="notice confirm" role="alertdialog">
          <div>
            <strong>{{ t('restocking.confirmTitle') }}</strong>
            {{ t('restocking.confirmMessage', { count: items.length, total: money(totalCost) }) }}
          </div>
          <div class="notice-actions">
            <button type="button" class="btn-secondary" :disabled="submitting" @click="confirming = false">
              {{ t('restocking.cancel') }}
            </button>
            <button type="button" class="btn-primary" :disabled="submitting || !canPlaceOrder" @click="submitOrder">
              {{ submitting ? t('restocking.submitting') : t('restocking.confirm') }}
            </button>
          </div>
        </div>

        <div v-if="items.length === 0" class="empty-state">{{ t('restocking.empty') }}</div>
        <div v-else class="table-container" :class="{ stale: refreshing }">
          <table>
            <thead>
              <tr>
                <th>{{ t('restocking.table.sku') }}</th>
                <th>{{ t('restocking.table.item') }}</th>
                <th>{{ t('restocking.table.trend') }}</th>
                <th class="num">{{ t('restocking.table.onOrder') }}</th>
                <th class="num">{{ t('restocking.table.demandIncrease') }}</th>
                <th class="num">{{ t('restocking.table.quantity') }}</th>
                <th class="num">{{ t('restocking.table.unitCost') }}</th>
                <th class="num">{{ t('restocking.table.lineCost') }}</th>
                <th class="num">{{ t('restocking.table.leadTime') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in items" :key="item.item_sku">
                <td><strong>{{ item.item_sku }}</strong></td>
                <td>{{ item.item_name }}</td>
                <td>
                  <span :class="['badge', item.trend]">{{ trendLabel(item.trend) }}</span>
                </td>
                <td class="num">{{ item.on_order.toLocaleString() }}</td>
                <td class="num">{{ item.demand_gap.toLocaleString() }}</td>
                <td class="num">{{ item.quantity.toLocaleString() }}</td>
                <td class="num">{{ money(item.unit_cost) }}</td>
                <td class="num"><strong>{{ money(item.line_cost) }}</strong></td>
                <td class="num">{{ item.lead_time_days }}</td>
              </tr>
            </tbody>
            <tfoot>
              <tr>
                <td colspan="5"><strong>{{ t('restocking.totals') }}</strong></td>
                <td class="num">
                  <strong>{{ items.reduce((sum, i) => sum + i.quantity, 0).toLocaleString() }}</strong>
                </td>
                <td></td>
                <td class="num"><strong>{{ money(totalCost) }}</strong></td>
                <td></td>
              </tr>
            </tfoot>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.budget-layout {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 1fr);
  gap: 1.5rem;
  align-items: center;
}

.budget-value {
  font-size: 2.25rem;
  font-weight: 700;
  color: #0f172a;
  letter-spacing: -0.025em;
  margin-bottom: 0.75rem;
}

.budget-slider {
  -webkit-appearance: none;
  appearance: none;
  width: 100%;
  height: 8px;
  border-radius: 4px;
  outline: none;
  cursor: pointer;
  background: linear-gradient(to right, #2563eb var(--fill), #e2e8f0 var(--fill));
}

.budget-slider:disabled {
  cursor: not-allowed;
  opacity: 0.6;
}

.budget-slider::-webkit-slider-thumb {
  -webkit-appearance: none;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: #ffffff;
  border: 2px solid #2563eb;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.2);
}

.budget-slider::-moz-range-thumb {
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: #ffffff;
  border: 2px solid #2563eb;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.2);
}

.budget-slider:focus-visible {
  outline: 2px solid #93c5fd;
  outline-offset: 4px;
}

.slider-scale {
  display: flex;
  justify-content: space-between;
  margin-top: 0.5rem;
  font-size: 0.813rem;
  color: #64748b;
}

.budget-figures {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 1rem;
}

.budget-figures .stat-card {
  padding: 1rem;
}

.figure-value {
  font-size: 1.5rem;
  font-weight: 700;
  letter-spacing: -0.025em;
}

.stat-card.info .figure-value {
  color: #2563eb;
}

.stat-card.success .figure-value {
  color: #059669;
}

.num {
  text-align: right;
  white-space: nowrap;
}

tfoot td {
  border-top: 2px solid #e2e8f0;
  background: #f8fafc;
  color: #0f172a;
}

.stale {
  opacity: 0.6;
  transition: opacity 0.15s ease;
}

.empty-state {
  padding: 2rem 1rem;
  text-align: center;
  color: #64748b;
  font-size: 0.938rem;
}

.btn-primary,
.btn-secondary {
  padding: 0.5rem 1rem;
  border-radius: 6px;
  font-size: 0.875rem;
  font-weight: 600;
  cursor: pointer;
  border: 1px solid transparent;
  transition: background-color 0.15s ease;
}

.btn-primary {
  background: #2563eb;
  color: #ffffff;
}

.btn-primary:hover:not(:disabled) {
  background: #1d4ed8;
}

.btn-secondary {
  background: #ffffff;
  color: #334155;
  border-color: #cbd5e1;
}

.btn-secondary:hover:not(:disabled) {
  background: #f1f5f9;
}

.btn-primary:disabled,
.btn-secondary:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.notice {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.75rem;
  padding: 0.875rem 1rem;
  border-radius: 8px;
  margin-bottom: 1rem;
  font-size: 0.938rem;
}

.notice.success {
  background: #ecfdf5;
  border: 1px solid #a7f3d0;
  color: #065f46;
}

.notice.confirm {
  background: #eff6ff;
  border: 1px solid #bfdbfe;
  color: #1e3a8a;
}

.notice-actions {
  display: flex;
  gap: 0.5rem;
}

.notice-link {
  color: #065f46;
  font-weight: 600;
  text-decoration: underline;
}

@media (max-width: 768px) {
  .budget-layout {
    grid-template-columns: 1fr;
  }
}
</style>
