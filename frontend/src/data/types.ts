/** 纯前端数据层的公共类型：与全栈版后端返回的结构保持一致，换回后端时页面不用改。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  metrics: string[]
  /** 登记弹窗中非必填的字段（如回单认领流程自动写入的凭据字段）。 */
  optionalFields?: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
}

export type ReceiptCandidate = {
  合同编号: string
  关联申请: string
  合同状态: string
  当前欠款: number
  应还日期: string
  逾期天数: string
  还款记录: number[]
}

export type ReceiptSearchResult = {
  amount: number
  items: EntryRow[]
  total: number
  candidates: ReceiptCandidate[]
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
