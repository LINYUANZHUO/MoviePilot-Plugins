/**
 * 视图层的数据整理工具。
 *
 * 后端 page.py 里已有一份同样的磁盘归并逻辑，这里必须再实现一次：
 * Vue 模式下 get_page() 返回空数组，页面完全由前端渲染，拿到的只是
 * /report 的原始 snapshot。两份实现要保持同一套规则，尤其是
 * **必须按 device 归并而不是按容量**——两块同型号硬盘容量完全一致。
 */

/** 分级阈值，与后端 _score_color 保持一致 */
export function scoreLevel(score) {
  if (score >= 90) return 'ok'
  if (score >= 70) return 'warning'
  return 'critical'
}

/** 告警级别到语义色的映射 */
export function levelOf(alert) {
  const level = alert?.level || 'info'
  if (level === 'critical') return 'critical'
  if (level === 'warning') return 'warning'
  return 'info'
}

/** 告警级别显示文字（后端已给 label，缺失时兜底） */
export function levelLabel(alert) {
  if (alert?.level === 'critical') return '严重'
  if (alert?.level === 'warning') return '注意'
  return '提示'
}

/**
 * 把目录级存储记录归并成盘级记录。
 *
 * @param {Array} storages 后端采集的目录级记录
 * @returns {Array} 盘级记录，按使用率降序
 */
export function groupByDisk(storages) {
  if (!Array.isArray(storages)) return []
  const grouped = new Map()

  for (const item of storages) {
    // 设备号优先。容量相同不代表同一块盘——同型号硬盘容量一模一样，
    // 用容量作键会把它们错并成一块，用户会以为只有 2 块盘告急。
    const key = item.device
      ? `dev:${item.device}`
      : `total:${item.total ?? item.name ?? ''}`

    const name = String(item.name || '')
    const disk = name.includes(' / ') ? name.split(' / ')[0] : name
    const dir = name.includes(' / ') ? name.split(' / ').slice(1).join(' / ') : name

    if (!grouped.has(key)) {
      grouped.set(key, {
        key,
        disk,
        total: item.total ?? 0,
        percent: 0,
        free: item.free ?? 0,
        low: false,
        dirs: [],
      })
    }

    const record = grouped.get(key)
    // 同盘取最高使用率、最小剩余，宁严勿松
    record.percent = Math.max(record.percent, Number(item.percent) || 0)
    record.free = Math.min(record.free, item.free ?? 0)
    record.low = record.low || Boolean(item.low)
    if (!record.dirs.includes(dir)) record.dirs.push(dir)
  }

  return [...grouped.values()].sort((a, b) => b.percent - a.percent)
}

/** 数据是否明显不完整（与后端 data_is_incomplete 同口径） */
export function dataIsIncomplete(snapshot) {
  if (!snapshot) return false
  return (
    (snapshot.subscribe_total ?? 0) === 0 &&
    (snapshot.transfer_recent ?? 0) === 0 &&
    (snapshot.download_recent ?? 0) === 0 &&
    !(snapshot.errors?.length)
  )
}

/** 数字加千分位，等宽字体下更好读 */
export function fmtNum(value) {
  const n = Number(value)
  if (!Number.isFinite(n)) return '—'
  return n.toLocaleString('zh-CN')
}

/** 容量保留一位小数 */
export function fmtGB(value) {
  const n = Number(value)
  if (!Number.isFinite(n)) return '—'
  return n >= 100 ? n.toFixed(0) : n.toFixed(1)
}

/** 使用率，一位小数 */
export function fmtPercent(value) {
  const n = Number(value)
  if (!Number.isFinite(n)) return '—'
  return `${n.toFixed(1)}`
}

/**
 * 把 AI 文本拆成「第一句 + 其余」。
 *
 * 模型输出固定是「先一句话总结，再列建议」，第一句天然适合当折叠标题。
 */
export function splitAiText(text) {
  const full = String(text || '').trim()
  if (!full) return { head: '', rest: '' }
  const idx = full.indexOf('。')
  if (idx < 0 || idx === full.length - 1) return { head: full, rest: '' }
  return { head: full.slice(0, idx + 1), rest: full.slice(idx + 1).trim() }
}
