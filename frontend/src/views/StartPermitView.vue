<template>
  <section class="page" data-module="start_permit">
    <header class="page-head">
      <div>
        <h2>工序开工核验</h2>
        <p class="page-desc">
          班组提交开工请求时冻结受理交底版本；主管按现行交底核验，实际到岗班组全部完成新版签认后才发证，
          回执注明实际使用的交底版本。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" type="button" data-testid="refresh-todo" @click="reload">刷新待办</button>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">待核验请求</span>
        <strong class="stat-value">{{ todoItems.length }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">需补签</span>
        <strong class="stat-value">{{ todoItems.filter((i) => i.是否需要补签).length }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">交底已换版</span>
        <strong class="stat-value">{{ todoItems.filter((i) => i.版本是否变更).length }}</strong>
      </article>
    </div>

    <form class="filter-bar" @submit.prevent="reload">
      <label class="filter-item">
        <span>工序名称</span>
        <input v-model="processFilter" data-testid="filter-process" placeholder="按工序过滤待办" />
      </label>
      <button class="btn" type="submit">查询</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th>工序</th>
          <th>班组</th>
          <th>请求人</th>
          <th>受理时交底版本</th>
          <th>当前交底版本</th>
          <th>版本核对</th>
          <th>补签要求</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="item in todoItems" :key="item.id" :data-testid="`todo-${item.id}`">
          <td>{{ item.工序名称 }}</td>
          <td>{{ item.班组编号 }}</td>
          <td>{{ item.请求人 }}</td>
          <td>V{{ item.受理交底版本 ?? '—' }}</td>
          <td>V{{ item.当前交底版本 ?? '—' }}</td>
          <td>
            <span :class="item.版本是否变更 ? 'status-alert' : 'status-done'">
              {{ item.版本是否变更 ? '已换版' : '一致' }}
            </span>
          </td>
          <td>
            <span v-if="item.是否需要补签" class="status-alert">需补签：{{ item.补签原因 }}</span>
            <span v-else class="status-done">无需补签</span>
          </td>
          <td class="row-actions">
            <button
              class="link"
              type="button"
              :data-testid="`verify-${item.id}`"
              @click="verify(item, true)"
            >
              核验发证
            </button>
            <button
              class="link"
              type="button"
              :data-testid="`reject-${item.id}`"
              @click="verify(item, false)"
            >
              驳回
            </button>
          </td>
        </tr>
        <tr v-if="!todoItems.length">
          <td colspan="8" class="empty-state">暂无待核验的开工请求</td>
        </tr>
      </tbody>
    </table>

    <h3 class="section-title">班组提交开工请求</h3>
    <form class="filter-bar" @submit.prevent="submitRequest">
      <label class="filter-item">
        <span>工序名称</span>
        <input v-model="form.process" data-testid="req-process" required />
      </label>
      <label class="filter-item">
        <span>班组编号</span>
        <input v-model="form.crew" data-testid="req-crew" required />
      </label>
      <label class="filter-item">
        <span>请求人</span>
        <input v-model="form.requester" data-testid="req-requester" />
      </label>
      <button class="btn primary" data-testid="submit-request" type="submit">提交开工请求</button>
    </form>

    <footer class="page-foot">
      <span v-if="message" :class="ok ? 'ok-text' : 'error-text'">{{ message }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  fetchStartPermitTodo,
  submitStartPermitRequest,
  verifyStartPermit,
  type PermitTodoItem,
} from '@/api/backend-service'

const todoItems = ref<PermitTodoItem[]>([])
const processFilter = ref('')
const form = ref({ process: '', crew: '', requester: '' })
const message = ref('')
const ok = ref(true)

async function reload() {
  message.value = ''
  try {
    const payload = await fetchStartPermitTodo(processFilter.value || undefined)
    todoItems.value = payload.items
  } catch (e) {
    message.value = e instanceof Error ? e.message : '待办读取失败'
    ok.value = false
  }
}

async function submitRequest() {
  message.value = ''
  try {
    const r = await submitStartPermitRequest({ ...form.value })
    message.value = r.message
    ok.value = r.ok
    if (r.ok) form.value = { process: '', crew: '', requester: '' }
    await reload()
  } catch (e) {
    message.value = e instanceof Error ? e.message : '提交失败'
    ok.value = false
  }
}

async function verify(item: PermitTodoItem, approve: boolean) {
  message.value = ''
  try {
    const r = await verifyStartPermit(item.id, approve)
    message.value = r.message
    ok.value = r.ok
    await reload()
  } catch (e) {
    message.value = e instanceof Error ? e.message : '核验失败'
    ok.value = false
  }
}

onMounted(reload)
</script>

<style scoped>
.section-title { margin: 24px 0 12px; font-size: 15px; }
.ok-text { color: #2f855a; }
.status-done { color: #2f855a; }
.status-alert { color: #c53030; }
</style>
