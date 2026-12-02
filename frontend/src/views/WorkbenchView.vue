<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <section v-if="dispatch" class="dispatch-panel" :data-testid="`dispatch-${meta.key}`">
      <h3>现场接乘操作</h3>
      <ul class="dispatch-notes">
        <li v-for="note in dispatch.notes" :key="note">{{ note }}</li>
      </ul>
      <div class="dispatch-grid">
        <article v-for="item in dispatch.actions" :key="item.action" class="dispatch-card">
          <strong>{{ item.label }}</strong>
          <p class="dispatch-hint">{{ item.hint }}</p>
          <label v-for="field in item.fields" :key="field" class="create-field">
            <span>{{ field }}</span>
            <input
              v-model="dispatchValues[item.action][field]"
              :data-testid="`dispatch-${item.action}-${field}`"
              :placeholder="`本次${item.label}的${field}`"
            />
          </label>
          <button
            class="btn primary"
            type="button"
            :data-testid="`dispatch-run-${item.action}`"
            @click="runDispatch(item)"
          >
            对选中{{ dispatchTarget }}：{{ item.label }}
          </button>
        </article>
      </div>
      <p class="dispatch-target">
        {{ dispatchTarget }}：<strong>{{ selectedRow ? `${selectedRow['登记编号'] || selectedRow.id}（${selectedRow.id}）` : `未选择，请在表格中点选一行` }}</strong>
      </p>
    </section>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in displayFields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in displayFields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in rowActions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <button
              v-if="dispatch"
              class="link"
              type="button"
              :data-testid="`select-${row.id}`"
              @click="selectRow(row)"
            >
              选中{{ meta.key === 'venue' ? '场地' : '车辆' }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import { dispatchMeta, isDispatchAction } from '@/data/dispatch'
import type { DispatchAction } from '@/data/dispatch'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const dispatch = dispatchMeta(meta.key)
const rowActions = dispatch
  ? meta.actions.filter((action) => !isDispatchAction(meta, action))
  : meta.actions
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
/** 婚车调度、场地面审额外展示泊位和凭单字段，课本表格与现场字段一起看。 */
const displayFields = dispatch ? [...meta.fields, ...(dispatch.extraFields ?? [])] : meta.fields
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const selectedRow = ref<EntryRow | null>(null)
const dispatchTarget = computed(() => (meta.key === 'venue' ? '选中场地' : '选中车辆'))
const dispatchValues = ref<Record<string, Record<string, string>>>(
  Object.fromEntries(
    (dispatch?.actions ?? []).map((item) => [
      item.action,
      Object.fromEntries(item.fields.map((field) => [field, ''])),
    ]),
  ),
)
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  if (dispatch && isDispatchAction(meta, action)) {
    selectRow(row)
    await runDispatch(dispatch.actions.find((item) => item.action === action)!, row)
    return
  }
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

function selectRow(row: EntryRow) {
  selectedRow.value = row
}

async function runDispatch(item: DispatchAction, target?: EntryRow) {
  const row = target ?? selectedRow.value
  if (!row) {
    errorMessage.value = '请先在表格里选中一辆车，再执行现场操作'
    return
  }
  const values = Object.fromEntries(
    Object.entries(dispatchValues.value[item.action] ?? {}).filter(([, value]) => value !== ''),
  )
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), item.action, values)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
    if (selectedRow.value) {
      selectedRow.value = payload.items.find((row) => Number(row.id) === Number(selectedRow.value?.id)) ?? null
    }
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>
