import { useEffect, useRef, useState } from 'react'
import { GraphView, type GraphData } from './GraphView.js'

type DataFile = { name: string; bytes: number }
type Preview = { name: string; lines: string[]; offset: number; next_offset: number; eof: boolean; encoding: string; bytes: number }

export async function resource(action: string, parameters: Record<string, string> = {}) {
  const query = new URLSearchParams({ action, ...parameters })
  const response = await fetch(`/api/resources/movielens?${query}`)
  const data = await response.json()
  if (!response.ok) throw new Error(data.error || '无法读取数据')
  return data
}

export function DataPanel({ sessionId, revision, open, onAvailability, onClose }: { sessionId?: string; revision: number; open: boolean; onAvailability: (available: boolean) => void; onClose: () => void }) {
  const [files, setFiles] = useState<DataFile[]>([])
  const [preview, setPreview] = useState<Preview | null>(null)
  const [error, setError] = useState('')
  const [tab, setTab] = useState('files')
  const [graph, setGraph] = useState<GraphData | null>(null)
  const [expanded, setExpanded] = useState(false)
  const [loading, setLoading] = useState(false)
  const request = useRef(0)
  const previewRequest = useRef(0)

  async function refreshGraph() {
    const sequence = ++request.current
    if (!sessionId) { setGraph(null); onAvailability(false); return }
    setLoading(true)
    try {
      const value = await resource('graph', { session_id: sessionId })
      if (sequence === request.current) { setGraph(value); onAvailability(value.status === 'completed'); setError('') }
    } catch (failure) { if (sequence === request.current) { setError(String(failure)); onAvailability(false) } }
    finally { if (sequence === request.current) setLoading(false) }
  }

  useEffect(() => {
    let active = true
    void resource('files').then(value => { if (active) setFiles(value.files) }).catch(failure => { if (active) setError(String(failure)) })
    return () => { active = false }
  }, [])
  useEffect(() => {
    setGraph(null); setExpanded(false); onAvailability(false)
    void refreshGraph()
    return () => { request.current++ }
  }, [sessionId, revision])

  async function readFile(name: string, offset = 0) {
    const sequence = ++previewRequest.current
    setLoading(true)
    try {
      const value = await resource('preview', { name, offset: String(offset) })
      if (sequence === previewRequest.current) { setPreview(value); setError('') }
    } catch (failure) { if (sequence === previewRequest.current) setError(String(failure)) }
    finally { if (sequence === previewRequest.current) setLoading(false) }
  }

  return <aside className="data-panel" aria-label="MovieLens 数据与图谱" hidden={!open}>
    <div className="data-panel-heading"><strong>数据与图谱</strong><button onClick={() => { void refreshGraph(); void resource('files').then(value => setFiles(value.files)).catch(failure => setError(String(failure))) }} aria-label="刷新文件和图谱">↻</button><button onClick={onClose} aria-label="关闭数据栏">×</button></div>
    <div className="data-tabs"><button className={tab === 'files' ? 'active' : ''} onClick={() => setTab('files')}>原始文件</button><button className={tab === 'graph' ? 'active' : ''} onClick={() => setTab('graph')}>知识图谱</button></div>
    {tab === 'files' ? <>
      <div className="data-file-list"><small>MovieLens 原始数据 · 只读</small>
        {files.length === 0 && <p>尚未配置原始数据目录。</p>}
        {files.map(file => <button key={file.name} className={preview?.name === file.name ? 'active' : ''} onClick={() => void readFile(file.name)}><span>▤ {file.name}</span><small>{(file.bytes / 1024).toFixed(1)} KB</small></button>)}
      </div>
      <section className="file-preview"><h3>{preview?.name || '选择一个文件'}</h3>
        {preview ? <><p>{preview.encoding} · 从字节 {preview.offset} 开始的最多 100 行</p><pre>{preview.lines.join('\n')}</pre><div className="preview-actions"><button onClick={() => void readFile(preview.name)}>回到开头</button><button disabled={preview.eof || loading} onClick={() => void readFile(preview.name, preview.next_offset)}>下一页</button></div></> : <p>点击文件查看原始内容，保留 :: 分隔符和邮编前导零。</p>}
      </section>
    </> : <section className="graph-status">
      {loading && <p role="status">正在校验图谱…</p>}
      {graph?.status === 'completed' && graph.report ? <><span className="graph-valid">图谱校验通过</span><dl><dt>版本</dt><dd>{graph.report.graph_version}</dd><dt>实体</dt><dd>{graph.report.counts.entities.toLocaleString()}</dd><dt>关系</dt><dd>{graph.report.counts.relations.toLocaleString()}</dd><dt>训练截止</dt><dd>{graph.report.input.T1}</dd></dl><button className="graph-open" onClick={() => setExpanded(true)}>打开交互图谱浏览器 ↗</button><p>用户、电影、类型按颜色区分。点选节点查看来源、版本与训练期关系。</p></> : <p>{graph?.reason || '先在当前对话运行「构建知识图谱」。'}</p>}
    </section>}
    {error && <p className="error" role="alert">{error}</p>}
    {expanded && graph && sessionId && <GraphView initial={graph} sessionId={sessionId} onClose={() => setExpanded(false)} />}
  </aside>
}
