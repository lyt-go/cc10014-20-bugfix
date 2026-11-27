import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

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
  extra: Record<string, string> = {},
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, ...extra }),
  })
  return await response.json()
}

// ── 交底版本化与开工核验专用接口 ──

export type AttendancePayload = {
  crew: string
  signer?: string
  workers?: string
}

export type PermitRequestPayload = {
  process: string
  crew: string
  requester?: string
  remark?: string
}

export type PermitTodoItem = {
  id: number
  工序名称: string
  班组编号: string
  请求人: string
  受理交底版本: number | null
  当前交底版本: number | null
  许可状态: string
  发证交底版本: number | null
  是否需要补签: boolean
  补签原因: string
  版本是否变更: boolean
  失效原因: string
}

export async function signBriefingAttendance(
  briefingId: number,
  payload: AttendancePayload,
): Promise<ActionResult> {
  const response = await request(`/api/safety_briefing/${briefingId}/attendance`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return await response.json()
}

export async function submitStartPermitRequest(
  payload: PermitRequestPayload,
): Promise<ActionResult> {
  const response = await request('/api/start_permit/requests', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return await response.json()
}

export async function fetchStartPermitTodo(
  process?: string,
): Promise<{ items: PermitTodoItem[]; total: number }> {
  const query = process ? `?${new URLSearchParams({ process }).toString()}` : ''
  const response = await request(`/api/start_permit/todo${query}`)
  if (!response.ok) throw new Error('开工核验待办读取失败')
  return await response.json()
}

export async function verifyStartPermit(
  permitId: number,
  approve: boolean,
  remark = '',
): Promise<ActionResult> {
  const response = await request(`/api/start_permit/${permitId}/verify`, {
    method: 'POST',
    body: JSON.stringify({ approve, remark }),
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

export type DependentStatus = {
  module: string
  entry_id: number
  entry: Record<string, unknown>
  upstream: { module: string; id: number; name: string; status: string }[]
  downstream: { module: string; id: number; name: string; status: string }[]
}

export async function fetchDependentStatus(
  moduleKey: string,
  entryId: number,
): Promise<DependentStatus> {
  const response = await request(`/api/cross-module/dependent-status/${moduleKey}/${entryId}`)
  if (!response.ok) throw new Error('跨模块状态查询失败')
  return await response.json()
}

export async function fetchDependencyGraph(): Promise<{ nodes: unknown[]; edges: unknown[] }> {
  const response = await request('/api/cross-module/dependency-graph')
  if (!response.ok) throw new Error('依赖图加载失败')
  return await response.json()
}
