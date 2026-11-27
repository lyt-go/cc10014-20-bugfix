<template>
  <section class="page" data-module="safety_briefing">
    <header class="page-head">
      <div>
        <h2>安全交底（版本化）</h2>
        <p class="page-desc">
          交底按版本管理，班组逐版签到；重新交底只作废旧版覆盖班组的签到，旧记录与旧签认保留可追溯，
          无关班组的原签认继续有效。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" type="button" data-testid="refresh" @click="reload">刷新</button>
      </div>
    </header>

    <table class="data-table">
      <thead>
        <tr>
          <th>交底工序</th>
          <th>版本</th>
          <th>适用班组</th>
          <th>状态</th>
          <th>版本状态</th>
          <th>交底人</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in briefings" :key="String(row.id)" :data-testid="`briefing-${row.id}`">
          <td>{{ row.交底工序 }}</td>
          <td>V{{ row.交底版本 ?? 1 }}</td>
          <td>{{ row.适用班组 || '不限班组' }}</td>
          <td>{{ row.status }}</td>
          <td>
            <span :class="row.版本状态 === '已换版' ? 'status-alert' : 'status-done'">
              {{ row.版本状态 || '现行' }}
            </span>
          </td>
          <td>{{ row.交底人 || '—' }}</td>
          <td class="row-actions">
            <button
              v-if="row.status === '待交底'"
              class="link"
              type="button"
              :data-testid="`brief-${row.id}`"
              @click="doAction(row.id, '执行交底')"
            >
              执行交底
            </button>
            <button
              v-if="row.版本状态 !== '已换版' && row.status !== '已过期'"
              class="link"
              type="button"
              :data-testid="`sign-${row.id}`"
              @click="openSign(row)"
            >
              班组签到
            </button>
            <button
              v-if="row.版本状态 !== '已换版'"
              class="link"
              type="button"
              :data-testid="`rebrief-${row.id}`"
              @click="openRebrief(row)"
            >
              重新交底
            </button>
          </td>
        </tr>
        <tr v-if="!briefings.length">
          <td colspan="7" class="empty-state">暂无交底记录</td>
        </tr>
      </tbody>
    </table>

    <h3 class="section-title">班组签到记录</h3>
    <table class="data-table">
      <thead>
        <tr>
          <th>交底工序</th>
          <th>交底版本</th>
          <th>班组</th>
          <th>签到人员</th>
          <th>签到状态</th>
          <th>失效原因</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="att in attendances" :key="String(att.id)">
          <td>{{ att.交底工序 }}</td>
          <td>V{{ att.交底版本 }}</td>
          <td>{{ att.班组编号 }}</td>
          <td>{{ att.签到人员 }}</td>
          <td>
            <span :class="att.签到状态 === '有效' ? 'status-done' : 'status-alert'">
              {{ att.签到状态 }}
            </span>
          </td>
          <td>{{ att.失效原因 || '—' }}</td>
        </tr>
        <tr v-if="!attendances.length">
          <td colspan="6" class="empty-state">暂无签到记录</td>
        </tr>
      </tbody>
    </table>

    <div v-if="signTarget" class="modal-backdrop" data-testid="sign-modal">
      <form class="modal" @submit.prevent="submitSign">
        <h3>班组签到 — {{ signTarget.交底工序 }} V{{ signTarget.交底版本 ?? 1 }}</h3>
        <label class="create-field">
          <span>班组编号</span>
          <input v-model="signForm.crew" data-testid="sign-crew" required />
        </label>
        <label class="create-field">
          <span>签到人员</span>
          <input v-model="signForm.signer" data-testid="sign-signer" />
        </label>
        <label class="create-field">
          <span>实际到岗人员</span>
          <input v-model="signForm.workers" data-testid="sign-workers" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="signTarget = null">取消</button>
          <button class="btn primary" data-testid="sign-submit" type="submit">确认签到</button>
        </div>
      </form>
    </div>

    <div v-if="rebriefTarget" class="modal-backdrop" data-testid="rebrief-modal">
      <form class="modal" @submit.prevent="submitRebrief">
        <h3>重新交底 — {{ rebriefTarget.交底工序 }}</h3>
        <p class="modal-hint">
          留空则新版沿用原适用班组；填写后仅覆盖所列班组，范围外班组的旧签认继续有效。
        </p>
        <label class="create-field">
          <span>新版适用班组（顿号分隔，可留空）</span>
          <input v-model="rebriefScope" data-testid="rebrief-scope" placeholder="如：甲班、乙班" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="rebriefTarget = null">取消</button>
          <button class="btn primary" data-testid="rebrief-submit" type="submit">确认换版</button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span v-if="message" :class="ok ? 'ok-text' : 'error-text'">{{ message }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  listEntries,
  runAction,
  signBriefingAttendance,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const briefings = ref<EntryRow[]>([])
const attendances = ref<EntryRow[]>([])
const message = ref('')
const ok = ref(true)

const signTarget = ref<EntryRow | null>(null)
const signForm = ref({ crew: '', signer: '', workers: '' })
const rebriefTarget = ref<EntryRow | null>(null)
const rebriefScope = ref('')

async function reload() {
  message.value = ''
  try {
    const [b, a] = await Promise.all([
      listEntries('safety_briefing', {}),
      listEntries('briefing_attendance', {}),
    ])
    briefings.value = b.items
    attendances.value = a.items
  } catch (e) {
    message.value = e instanceof Error ? e.message : '数据读取失败'
    ok.value = false
  }
}

async function doAction(id: number, action: string, extra: Record<string, string> = {}) {
  const r = await runAction('safety_briefing', id, action, extra)
  message.value = r.message
  ok.value = r.ok
  await reload()
}

function openSign(row: EntryRow) {
  signTarget.value = row
  signForm.value = { crew: '', signer: '', workers: '' }
}

async function submitSign() {
  if (!signTarget.value) return
  const r = await signBriefingAttendance(Number(signTarget.value.id), { ...signForm.value })
  message.value = r.message
  ok.value = r.ok
  signTarget.value = null
  await reload()
}

function openRebrief(row: EntryRow) {
  rebriefTarget.value = row
  rebriefScope.value = ''
}

async function submitRebrief() {
  if (!rebriefTarget.value) return
  const scope = rebriefScope.value.trim()
  const extra: Record<string, string> = scope ? { new_scope: scope } : {}
  await doAction(Number(rebriefTarget.value.id), '重新交底', extra)
  rebriefTarget.value = null
}

onMounted(reload)
</script>

<style scoped>
.section-title { margin: 24px 0 12px; font-size: 15px; }
.modal-backdrop { position: fixed; inset: 0; background: rgba(0,0,0,.35); display: flex; align-items: center; justify-content: center; z-index: 100; }
.modal { background: #fff; border-radius: 8px; padding: 24px; width: 460px; max-height: 80vh; overflow-y: auto; }
.create-field { display: flex; flex-direction: column; gap: 4px; margin-bottom: 12px; }
.create-field span { font-size: 13px; color: var(--text-secondary, #4a5568); }
.create-field input { padding: 6px 8px; border: 1px solid var(--border-color, #e2e8f0); border-radius: 4px; font-size: 13px; }
.modal-hint { font-size: 12px; color: var(--text-secondary, #4a5568); margin-bottom: 12px; }
.ok-text { color: #2f855a; }
.status-done { color: #2f855a; }
.status-alert { color: #c53030; }
</style>
