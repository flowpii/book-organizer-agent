function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (ch) => {
    switch (ch) {
      case '&':
        return '&amp;'
      case '<':
        return '&lt;'
      case '>':
        return '&gt;'
      case '"':
        return '&quot;'
      case "'":
        return '&#39;'
      default:
        return ch
    }
  })
}

function inline(text) {
  let out = escapeHtml(text)
  out = out.replace(/`([^`]+)`/g, '<code>$1</code>')
  out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
  return out
}

/** 轻量 Markdown 渲染：标题、加粗、行内代码、代码块、列表、引用、段落。 */
export function renderMarkdown(source) {
  const text = String(source || '').replace(/\r\n?/g, '\n')
  const lines = text.split('\n')
  const out = []
  let listType = null
  let i = 0

  const closeList = () => {
    if (listType) {
      out.push(listType === 'ol' ? '</ol>' : '</ul>')
      listType = null
    }
  }

  while (i < lines.length) {
    const line = lines[i]

    if (/^\s*```/.test(line)) {
      closeList()
      const buf = []
      i += 1
      while (i < lines.length && !/^\s*```/.test(lines[i])) {
        buf.push(lines[i])
        i += 1
      }
      i += 1
      out.push('<pre><code>' + escapeHtml(buf.join('\n')) + '</code></pre>')
      continue
    }

    if (!line.trim()) {
      closeList()
      i += 1
      continue
    }

    const heading = line.match(/^(#{1,4})\s+(.*)$/)
    if (heading) {
      closeList()
      const level = heading[1].length
      out.push(`<h${level}>${inline(heading[2])}</h${level}>`)
      i += 1
      continue
    }

    const ul = line.match(/^\s*[-*]\s+(.*)$/)
    if (ul) {
      if (listType !== 'ul') {
        closeList()
        out.push('<ul>')
        listType = 'ul'
      }
      out.push('<li>' + inline(ul[1]) + '</li>')
      i += 1
      continue
    }

    const ol = line.match(/^\s*\d+\.\s+(.*)$/)
    if (ol) {
      if (listType !== 'ol') {
        closeList()
        out.push('<ol>')
        listType = 'ol'
      }
      out.push('<li>' + inline(ol[1]) + '</li>')
      i += 1
      continue
    }

    if (/^>\s?/.test(line)) {
      closeList()
      const buf = []
      while (i < lines.length && /^>\s?/.test(lines[i])) {
        buf.push(lines[i].replace(/^>\s?/, ''))
        i += 1
      }
      out.push('<blockquote>' + buf.map(inline).join('<br>') + '</blockquote>')
      continue
    }

    closeList()
    const buf = [line]
    i += 1
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^(#{1,4}\s|```|\s*[-*]\s|>\s?)/.test(lines[i]) &&
      !/^\s*\d+\.\s+/.test(lines[i])
    ) {
      buf.push(lines[i])
      i += 1
    }
    out.push('<p>' + buf.map(inline).join('<br>') + '</p>')
  }
  closeList()
  return out.join('\n')
}

export function formatTime(value) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  const pad = (n) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(
    date.getHours()
  )}:${pad(date.getMinutes())}`
}

export function agentDisplay(type) {
  if (type === 'organizer') return '图书整理 Agent'
  if (type === 'librarian') return '图书问答 Agent'
  if (type === 'assistant') return '智能助手'
  return '助手'
}

export function agentIcon(type) {
  if (type === 'organizer') return '📚'
  if (type === 'librarian') return '💬'
  return '🤖'
}

export function statusLabel(status) {
  const map = {
    classified: '已分类',
    unmatched: '未匹配',
    untagged: '无可用标签',
    error: '失败',
    moved: '已移动',
    copied: '已复制',
    deduplicated: '已去重',
    skipped: '已跳过',
    skip: '跳过',
    move: '移动',
    copy: '复制',
    rename: '重命名',
    none: '保持不变',
  }
  return map[status] || status || '-'
}

export function statusTone(status) {
  if (status === 'classified' || status === 'moved' || status === 'copied' || status === '已分类') {
    return 'chip-green'
  }
  if (status === 'unmatched' || status === 'untagged' || status === 'skipped' || status === 'skip') {
    return 'chip-amber'
  }
  if (status === 'error') return 'chip-red'
  if (status === 'deduplicated') return 'chip-purple'
  return 'chip-gray'
}
