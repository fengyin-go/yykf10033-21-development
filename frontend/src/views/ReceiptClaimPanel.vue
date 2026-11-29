<template>
  <section class="receipt-panel" data-testid="receipt-panel">
    <header class="receipt-head">
      <div>
        <h3>回单金额检索与提前结清候选认领</h3>
        <p class="page-desc">
          按回单金额查找尚未分摊的到账回单，系统列出当前欠款匹配的候选合同；
          认领只生成提前结清待办，确认结清前回单不会核销任何合同，同一笔到账只准核销一份合同。
        </p>
      </div>
      <button class="btn" data-testid="open-register-receipt" type="button" @click="openRegister">
        登记到账回单
      </button>
    </header>

    <form class="analysis-form" @submit.prevent="search">
      <label>
        回单金额（元）
        <input
          v-model="amountInput"
          data-testid="receipt-amount-input"
          inputmode="decimal"
          placeholder="例如 1200"
          required
        />
      </label>
      <button class="btn primary" data-testid="receipt-search" type="submit" :disabled="searching">
        {{ searching ? '检索中…' : '按金额检索回单' }}
      </button>
      <span v-if="searched" class="receipt-hint" data-testid="receipt-search-summary">
        找到 {{ receiptResult?.total ?? 0 }} 张未分摊回单，{{ receiptResult?.candidates.length ?? 0 }} 份候选合同
      </span>
    </form>

    <p v-if="errorMessage" class="error-text" data-testid="receipt-error">{{ errorMessage }}</p>

    <template v-if="receiptResult">
      <h4 class="receipt-sub">未分摊回单（{{ receiptResult.items.length }}）</h4>
      <table class="data-table">
        <thead>
          <tr>
            <th>回单编号</th>
            <th>回单金额</th>
            <th>到账日期</th>
            <th>付款方</th>
            <th>核销状态</th>
            <th>认领合同</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="receipt in receiptResult.items" :key="String(receipt.id)" :data-testid="`receipt-row-${receipt.id}`">
            <td>{{ receipt['回单编号'] }}</td>
            <td>{{ formatAmount(receipt['回单金额']) }}</td>
            <td>{{ receipt['到账日期'] }}</td>
            <td>{{ receipt['付款方'] }}</td>
            <td>{{ receipt['核销状态'] }}</td>
            <td>{{ receipt['认领合同'] || '—' }}</td>
            <td>
              <select
                :value="pickedContract(receipt.id)"
                :data-testid="`receipt-contract-select-${receipt.id}`"
                @change="onPickContract(receipt.id, ($event.target as HTMLSelectElement).value)"
              >
                <option value="">选择候选合同</option>
                <option v-for="candidate in receiptResult.candidates" :key="candidate.合同编号" :value="candidate.合同编号">
                  {{ candidate.合同编号 }}（欠款 {{ formatAmount(candidate.当前欠款) }} 元）
                </option>
              </select>
              <button
                class="link"
                type="button"
                :data-testid="`receipt-claim-${receipt.id}`"
                :disabled="!pickedContract(receipt.id) || claiming"
                @click="claim(receipt)"
              >
                认领并生成待办
              </button>
            </td>
          </tr>
          <tr v-if="!receiptResult.items.length">
            <td colspan="7" class="empty-state">该金额没有未分摊回单，可能已全部核销</td>
          </tr>
        </tbody>
      </table>

      <h4 class="receipt-sub">候选合同（核对当前欠款与合同归属）</h4>
      <table class="data-table">
        <thead>
          <tr>
            <th>合同编号</th>
            <th>关联申请</th>
            <th>合同状态</th>
            <th>当前欠款</th>
            <th>应还日期</th>
            <th>逾期天数</th>
            <th>关联还款记录</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="candidate in receiptResult.candidates" :key="candidate.合同编号" :data-testid="`candidate-row-${candidate.合同编号}`">
            <td>{{ candidate.合同编号 }}</td>
            <td>{{ candidate.关联申请 }}</td>
            <td>{{ candidate.合同状态 }}</td>
            <td data-testid="candidate-debt">{{ formatAmount(candidate.当前欠款) }} 元</td>
            <td>{{ candidate.应还日期 }}</td>
            <td>{{ candidate.逾期天数 }}</td>
            <td>{{ candidate.还款记录.join('、') || '—' }}</td>
          </tr>
          <tr v-if="!receiptResult.candidates.length">
            <td colspan="7" class="empty-state">没有当前欠款恰好为 {{ formatAmount(receiptResult.amount) }} 元的未结清合同</td>
          </tr>
        </tbody>
      </table>
    </template>

    <div v-if="showRegister" class="modal-backdrop" data-testid="register-receipt-modal">
      <form class="modal" @submit.prevent="submitRegister">
        <h3>登记到账回单</h3>
        <p class="page-desc">登记后回单保持"待认领"，未确认归属前不会自动核为已结清。</p>
        <label v-for="field in registerFields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="registerValues[field]" :data-testid="`register-receipt-${field}`" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showRegister = false">取消</button>
          <button class="btn primary" data-testid="submit-register-receipt" type="submit" :disabled="claiming">
            确认登记
          </button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { ref } from 'vue'

import { claimReceipt, registerReceipt, searchReceipts } from '@/api/backend-service'
import type { EntryRow, ReceiptSearchResult } from '@/data/types'

const emit = defineEmits<{ (event: 'claimed', message: string): void }>()

const registerFields = ['回单编号', '回单金额', '到账日期', '付款方', '收款账号', '备注说明']

const amountInput = ref('1200')
const searching = ref(false)
const claiming = ref(false)
const searched = ref(false)
const errorMessage = ref('')
const receiptResult = ref<ReceiptSearchResult | null>(null)
const selectedByReceipt = ref<Record<number, string>>({})

const showRegister = ref(false)
const registerValues = ref<Record<string, string>>({})

function formatAmount(value: string | number | boolean | undefined): string {
  const num = Number(value ?? 0)
  return Number.isFinite(num) ? num.toFixed(2) : String(value ?? '')
}

function pickedContract(receiptId: number): string {
  return selectedByReceipt.value[receiptId] ?? ''
}

function onPickContract(receiptId: number, contractNo: string) {
  selectedByReceipt.value[receiptId] = contractNo
}

async function search() {
  errorMessage.value = ''
  searching.value = true
  try {
    receiptResult.value = await searchReceipts(amountInput.value.trim())
    searched.value = true
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '回单检索失败'
  } finally {
    searching.value = false
  }
}

async function claim(receipt: EntryRow) {
  const contractNo = pickedContract(Number(receipt.id))
  if (!contractNo) {
    errorMessage.value = '请先选择候选合同再认领'
    return
  }
  errorMessage.value = ''
  claiming.value = true
  try {
    const result = await claimReceipt(Number(receipt.id), contractNo, '提前还款经办')
    if (!result.ok) throw new Error(result.message)
    emit('claimed', result.message)
    await search()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '回单认领失败'
  } finally {
    claiming.value = false
  }
}

function openRegister() {
  registerValues.value = Object.fromEntries(registerFields.map((field) => [field, '']))
  showRegister.value = true
}

async function submitRegister() {
  errorMessage.value = ''
  try {
    const result = await registerReceipt(registerValues.value)
    if (!result.ok) throw new Error(result.message)
    showRegister.value = false
    emit('claimed', result.message)
    if (searched.value) await search()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '回单登记失败'
  }
}
</script>

<style scoped>
.receipt-panel {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 14px 16px;
  margin: 14px 0;
}
.receipt-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}
.receipt-sub {
  margin: 14px 0 6px;
  font-size: 14px;
}
.receipt-hint {
  font-size: 12px;
  color: var(--muted);
}
.receipt-panel select {
  padding: 4px 6px;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 13px;
  margin-right: 6px;
}
.link:disabled {
  color: #94a3b8;
  cursor: not-allowed;
}
</style>
