<script setup>
import { ref, computed, onMounted } from 'vue'

// 开发时连 8000；构建时传 VITE_API_BASE="" 走同源（由 FastAPI 托管 web/dist）
const API = import.meta.env.VITE_API_BASE !== undefined
  ? import.meta.env.VITE_API_BASE
  : 'http://127.0.0.1:8000'

const file = ref(null)
const history = ref([])
const loading = ref(false)
const error = ref('')

const toolList = ref([])          // 后端 /api/tools 返回的工具清单
const selected = ref(['triage'])  // 用户勾了哪些工具
const auto = ref(false)           // 自动调度：交给后端决定跑什么

const count = computed(() => history.value.length)

function onFileChange(e) {
  file.value = e.target.files[0] || null
  error.value = ''
}

async function analyze() {
  if (!file.value) return
  if (!auto.value && !selected.value.length) {
    error.value = '至少选一个工具（或者勾上自动调度）'
    return
  }

  loading.value = true
  error.value = ''

  // 前端按后缀猜一个，后端按文件头判一个 —— 两者不一致时最有意思
  const guessed = guessType(file.value.name)

  try {
    const fd = new FormData()
    fd.append('file', file.value)
    fd.append('mode', auto.value ? 'auto' : 'manual')
    if (!auto.value) fd.append('tools', selected.value.join(','))  // 勾了哪几个，就跑哪几个

    const res = await fetch(`${API}/api/analyze`, { method: 'POST', body: fd })
    if (!res.ok) {
      // 后端的报错在 detail 里，比如"不认识的工具：xxx"
      const body = await res.json().catch(() => ({}))
      throw new Error(body.detail || `HTTP ${res.status}`)
    }

    const data = await res.json()
    history.value.unshift(toItem({ ...data, guessed }, new Date().toLocaleTimeString()))
  } catch (e) {
    error.value = `请求失败：${e.message}　（后端启动了吗？）`
  } finally {
    loading.value = false
    file.value = null
    document.getElementById('fileInput').value = ''
  }
}

// 页面一打开：1) 拉工具清单 2) 去数据库把历史捞回来（这就是"刷新不丢"）
onMounted(async () => {
  try {
    const res = await fetch(`${API}/api/tools`)
    if (res.ok) toolList.value = (await res.json()).tools
  } catch {
    // 后端没开就算了，页面还能显示上传框
  }

  try {
    const res = await fetch(`${API}/api/history`)
    if (!res.ok) return
    const { items } = await res.json()
    history.value = items.map((row) => toItem(row, ''))
  } catch {
    // 同上
  }
})

// 数据库来的记录和刚分析完的记录，字段不完全一样，在这里抹平
function toItem(row, fallbackTime) {
  const tools = row.tools || {}
  // 不管哪个工具扫到了 flag / 嵌套文件，都汇总到列表上显示一遍
  const toolFlags = Object.values(tools).flatMap((r) => r.flags || [])
  const toolEmbedded = Object.values(tools).flatMap((r) => r.embedded || [])
  const seen = new Set()
  const embedded = [...(row.embedded || []), ...toolEmbedded].filter((e) => {
    const k = `${e.offset}|${e.name}`          // triage 和 carve 可能报同一处
    if (seen.has(k)) return false
    seen.add(k)
    return true
  })

  return {
    ...row,
    tools,
    guessed: row.guessed ?? guessType(row.filename || ''),
    flags: [...new Set([...(row.flags || []), ...toolFlags])],
    embedded,
    // created_at 形如 2026-11-11T14:55:04，取后面几位做显示
    time: row.created_at ? row.created_at.slice(5).replace('T', ' ') : fallbackTime,
  }
}

// 每个工具的一句话小结（不放后端，因为这是"怎么显示"的问题）
function toolSummary(name, r) {
  if (!r.ok) return '运行失败'
  if (name === 'strings') {
    const total = r.stats ? totalScanned(r.stats) : 0
    return total
      ? `显示 ${r.count} 条，共扫到 ${total} 条（${statsText(r.stats)}）`
      : `显示 ${r.count} 条`
  }
  if (name === 'carve') return r.count ? `${r.count} 处嵌套文件` : '没发现嵌套文件'
  if (name === 'lsb') {
    if (!r.count) return '没找到明显候选'
    return `${r.count} 个候选${r.flags.length ? '，命中 flag' : ''}`
  }
  if (name === 'unpack') {
    if (!r.count) return '没有压缩包结构'
    return `${r.count} 个条目${r.flags.length ? '，命中 flag' : ''}`
  }
  return ''
}

function toolLabel(name) {
  return toolList.value.find((t) => t.name === name)?.label || name
}

// strings 的分类统计：{"BOILER": 103, "NOISE": 77, ...}
function statsText(stats) {
  return Object.entries(stats).map(([k, v]) => `${k}:${v}`).join('  ')
}

function totalScanned(stats) {
  return Object.values(stats).reduce((a, b) => a + b, 0)
}

// 前端只有文件名，所以只能看后缀 —— 这正是它不可靠的原因
function guessType(name) {
  const ext = name.includes('.') ? name.split('.').pop().toLowerCase() : ''
  const map = {
    png: 'PNG 图片', jpg: 'JPEG 图片', jpeg: 'JPEG 图片', gif: 'GIF 图片',
    zip: 'ZIP 压缩包', rar: 'RAR 压缩包', '7z': '7z 压缩包',
    exe: 'Windows 可执行文件', txt: '文本文件', pdf: 'PDF 文档', md: 'Markdown 文档', psd: 'Photoshop 文件',
  }
  return map[ext] || `未知类型（.${ext || '无后缀'}）`
}
</script>

<template>
  <main class="wrap">
    <h1>我的第一个vue页面</h1>
    <p class="sub">前端 Vue 3 · 后端 FastAPI · 工具跑在 tools/*.py</p>

    <section class="card">
      <input id="fileInput" type="file" @change="onFileChange" />

      <div class="selected" :class="{ empty: !file }">
        {{ file ? `已选择：${file.name}` : '还没有选择文件' }}
      </div>

      <div class="tools">
        <label class="tool auto" :title="'勾上后由后端决定跑哪些工具，不再由你勾选'">
          <input v-model="auto" type="checkbox" />
          自动调度（agent）
        </label>
        <label
          v-for="t in toolList"
          :key="t.name"
          class="tool"
          :class="{ off: auto }"
          :title="t.desc"
        >
          <input v-model="selected" type="checkbox" :value="t.name" :disabled="auto" />
          {{ t.label }}
        </label>
        <span v-if="!toolList.length" class="dim">（后端没开，工具清单加载不到）</span>
      </div>

      <button :disabled="!file || loading" @click="analyze">
        {{ loading ? '分析中…' : '开始分析' }}
      </button>

      <p v-if="error" class="error">{{ error }}</p>
    </section>

    <section v-if="history.length" class="card">
      <h2>分析历史 <small>共 {{ count }} 条</small></h2>

      <ul>
        <li v-for="item in history" :key="item.id">
          <div class="row">
            <span class="name">{{ item.filename }}</span>
            <span class="time">{{ item.time }}</span>
          </div>

          <div class="line">
            <span class="label">后缀猜测</span>
            <span class="dim">{{ item.guessed }}</span>
          </div>
          <div class="line">
            <span class="label">实际类型</span>
            <span class="kind">{{ item.kind || '（没跑 triage）' }}</span>
          </div>
          <div v-if="item.category" class="line">
            <span class="label">归类</span>
            <span>{{ item.category }}</span>
          </div>
          <div class="line">
            <span class="label">大小</span>
            <span>{{ (item.size / 1024).toFixed(1) }} KB</span>
          </div>
          <div v-if="item.embedded.length" class="line">
            <span class="label">嵌套文件</span>
            <span class="warn">{{ item.embedded.length }} 处（{{ item.embedded.map((e) => e.name).join('、') }}）</span>
          </div>
          <div v-if="item.flags.length" class="line">
            <span class="label">疑似 flag</span>
            <span class="warn">{{ item.flags.join(' / ') }}</span>
          </div>

          <div v-if="item.agent && item.agent.steps && item.agent.steps.length" class="agent">
            <div class="label">自动调度</div>
            <ol class="steps">
              <li v-for="(s, i) in item.agent.steps" :key="i">
                <strong>{{ s.tool || '收工' }}</strong>
                <span class="dim">{{ s.reason }}</span>
                <span class="src">[{{ s.source }}]</span>
              </li>
            </ol>
          </div>

          <details v-if="Object.keys(item.tools).length">
            <summary>工具完整输出</summary>
            <div v-for="(r, name) in item.tools" :key="name" class="tool-out">
              <div class="tool-name">
                {{ toolLabel(name) }}
                <span v-if="toolSummary(name, r)" class="dim">· {{ toolSummary(name, r) }}</span>
              </div>
              <p v-if="!r.ok" class="error">{{ r.error || '工具运行失败' }}</p>
              <pre>{{ r.raw }}</pre>
            </div>
          </details>
          <details v-else-if="item.raw">
            <summary>查看工具完整输出</summary>
            <pre>{{ item.raw }}</pre>
          </details>
        </li>
      </ul>
    </section>
  </main>
</template>

<style scoped>
.wrap {
  max-width: 680px;
  margin: 0 auto;
  padding: 48px 20px;
  text-align: left;
}

h1 {
  margin: 0 0 4px;
  font-size: 28px;
}

.sub {
  margin: 0 0 28px;
  opacity: 0.6;
  font-size: 14px;
}

.card {
  border: 1px solid rgba(128, 128, 128, 0.3);
  border-radius: 10px;
  padding: 20px;
  margin-bottom: 20px;
}

.selected {
  margin: 14px 0;
  font-size: 14px;
}

.selected.empty {
  opacity: 0.45;
}

.tools {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  margin-bottom: 16px;
  font-size: 14px;
}

.tool {
  display: flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
}

.tool.off {
  opacity: 0.4;
  cursor: not-allowed;
}

.tool.auto {
  font-weight: 600;
}

.agent {
  margin-top: 10px;
  font-size: 13px;
}

.steps {
  margin: 4px 0 0;
  padding-left: 20px;
}

.steps li {
  padding: 2px 0;
  border: none;
  line-height: 1.7;
}

.steps strong {
  margin-right: 8px;
}

.src {
  margin-left: 6px;
  font-size: 11px;
  opacity: 0.45;
}

.dim {
  opacity: 0.55;
}

button {
  width: 100%;
  padding: 10px;
  border-radius: 8px;
  border: none;
  font-size: 15px;
  cursor: pointer;
}

button:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.error {
  margin: 12px 0 0;
  font-size: 13px;
  color: #e11d48;
}

h2 {
  margin: 0 0 14px;
  font-size: 17px;
}

h2 small {
  font-weight: normal;
  opacity: 0.55;
  font-size: 13px;
}

ul {
  list-style: none;
  padding: 0;
  margin: 0;
}

li {
  padding: 14px 0;
  border-top: 1px solid rgba(128, 128, 128, 0.2);
}

li:first-child {
  border-top: none;
}

.row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 6px;
}

.name {
  font-weight: 600;
  word-break: break-all;
}

.time {
  opacity: 0.5;
  font-size: 13px;
  flex-shrink: 0;
}

.line {
  display: flex;
  gap: 10px;
  font-size: 13px;
  line-height: 1.9;
}

.label {
  width: 68px;
  flex-shrink: 0;
  opacity: 0.55;
}

.kind {
  font-weight: 600;
}

.warn {
  color: #d97706;
}

details {
  margin-top: 8px;
  font-size: 13px;
}

summary {
  cursor: pointer;
  opacity: 0.6;
}

.tool-out + .tool-out {
  margin-top: 12px;
}

.tool-name {
  margin-top: 8px;
  font-weight: 600;
  font-size: 12px;
  opacity: 0.75;
}

pre {
  margin: 8px 0 0;
  padding: 10px;
  border-radius: 6px;
  background: rgba(128, 128, 128, 0.12);
  font-size: 12px;
  line-height: 1.6;
  overflow-x: auto;
  white-space: pre-wrap;
}
</style>
