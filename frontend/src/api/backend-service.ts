import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type {
  ActionResult,
  EntryRow,
  OverviewResult,
  PageResult,
  ReceiptSearchResult,
} from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

/** 还款管理：按回单金额检索未分摊回单及当前欠款匹配的候选合同。 */
export async function searchReceipts(amount: string): Promise<ReceiptSearchResult> {
  const query = new URLSearchParams({ amount }).toString()
  const response = await request(`/api/repayment/receipts?${query}`)
  if (!response.ok) throw new Error('回单检索失败')
  return await response.json()
}

/** 还款管理：把一笔未分摊回单认领给候选合同，生成带凭据的提前结清待办。 */
export async function claimReceipt(
  receiptId: number,
  contractNo: string,
  operator: string,
): Promise<ActionResult> {
  const response = await request('/api/repayment/receipts/claim', {
    method: 'POST',
    body: JSON.stringify({ receipt_id: receiptId, contract_no: contractNo, operator }),
  })
  return await response.json()
}

/** 还款管理：登记一笔到账回单，未认领前不会自动结清任何合同。 */
export async function registerReceipt(values: Record<string, string>): Promise<ActionResult> {
  const response = await request('/api/repayment/receipts', {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export type { EntryRow }
