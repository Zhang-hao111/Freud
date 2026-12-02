import { useEffect, useMemo, useRef, useState } from 'react'

export type OverviewNode = { id: string; kind: string; label: string; genres: string[] }
export type OverviewEdge = [number, number, number, number]
type Position = { x: number; y: number }
const colors: Record<string, string> = { user: '#7168df', movie: '#159b82', genre: '#d59b30' }
const world = 2200

function layout(nodes: OverviewNode[]): Position[] {
  const genres = nodes.filter(node => node.kind === 'genre').map(node => node.label).sort()
  const groups = new Map<string, number[]>()
  nodes.forEach((node, index) => {
    const group = node.kind === 'movie' ? node.genres[0] || '' : node.kind
    const members = groups.get(group) || []
    members.push(index); groups.set(group, members)
  })
  const positions: Position[] = new Array(nodes.length)
  for (const [group, members] of groups) members.forEach((index, order) => {
    let radius: number, angle: number
    if (group === 'user') {
      radius = 745 + 260 * Math.sqrt((order + 0.5) / members.length)
      angle = order * Math.PI * (3 - Math.sqrt(5))
    } else if (group === 'genre') {
      radius = 140; angle = genres.indexOf(nodes[index].label) / Math.max(1, genres.length) * Math.PI * 2
    } else {
      const sector = Math.max(0, genres.indexOf(group))
      angle = (sector + 0.1 + 0.8 * ((order * 0.61803398875) % 1)) / Math.max(1, genres.length) * Math.PI * 2
      radius = 250 + 415 * Math.sqrt((order + 0.5) / members.length)
    }
    positions[index] = { x: world / 2 + radius * Math.cos(angle), y: world / 2 + radius * Math.sin(angle) }
  })
  return positions
}

export function GraphCanvas({ nodes, edges, selectedId, onSelect }: {
  nodes: OverviewNode[]; edges: OverviewEdge[]; selectedId?: string; onSelect: (identifier: string) => void
}) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const viewport = useRef({ scale: 1, x: 0, y: 0, width: 1, height: 1 })
  const paint = useRef<() => void>(() => {})
  const pointer = useRef<{ x: number; y: number; startX: number; startY: number; dragged: boolean } | null>(null)
  const onSelectRef = useRef(onSelect)
  onSelectRef.current = onSelect
  const [visibleKinds, setVisibleKinds] = useState({ user: true, movie: true, genre: true })
  const [ratings, setRatings] = useState(true)
  const [genreEdges, setGenreEdges] = useState(true)
  const [minimumRating, setMinimumRating] = useState(1)
  const [zoom, setZoom] = useState(100)
  const positions = useMemo(() => layout(nodes), [nodes])
  const selectedIndex = useMemo(() => nodes.findIndex(node => node.id === selectedId), [nodes, selectedId])
  const visible = useMemo(() => nodes.map(node => visibleKinds[node.kind as keyof typeof visibleKinds]), [nodes, visibleKinds])
  const filteredEdges = useMemo(() => edges.filter(edge => visible[edge[0]] && visible[edge[1]]
    && (edge[2] ? ratings && edge[2] >= minimumRating : genreEdges)), [edges, visible, ratings, genreEdges, minimumRating])
  const raster = useMemo(() => {
    const layer = document.createElement('canvas')
    layer.width = world; layer.height = world
    const context = layer.getContext('2d')!
    context.lineWidth = 0.6
    for (const rated of [true, false]) {
      context.strokeStyle = rated ? '#8c92a91a' : '#bc943b36'
      context.beginPath()
      for (const edge of filteredEdges) {
        if (Boolean(edge[2]) !== rated) continue
        const source = positions[edge[0]], target = positions[edge[1]]
        context.moveTo(source.x, source.y); context.lineTo(target.x, target.y)
      }
      context.stroke()
    }
    return layer
  }, [filteredEdges, positions])

  function fit() {
    const view = viewport.current
    view.scale = Math.min(view.width, view.height) / (world + 80)
    view.x = (view.width - world * view.scale) / 2
    view.y = (view.height - world * view.scale) / 2
    setZoom(100); paint.current()
  }
  function magnify(factor: number, anchorX?: number, anchorY?: number) {
    const view = viewport.current
    const x = anchorX ?? view.width / 2, y = anchorY ?? view.height / 2
    const minimum = Math.min(view.width, view.height) / (world + 80)
    const next = Math.max(minimum * 0.5, Math.min(view.scale * factor, minimum * 60))
    view.x = x - (x - view.x) * next / view.scale
    view.y = y - (y - view.y) * next / view.scale
    view.scale = next; setZoom(Math.round(next / minimum * 100)); paint.current()
  }
  useEffect(() => {
    const element = canvas.current!
    let pending = 0
    const draw = () => {
      pending = 0
      const context = element.getContext('2d')!
      const view = viewport.current, ratio = window.devicePixelRatio || 1
      context.setTransform(ratio, 0, 0, ratio, 0, 0)
      context.clearRect(0, 0, view.width, view.height)
      context.translate(view.x, view.y); context.scale(view.scale, view.scale)
      context.drawImage(raster, 0, 0)
      if (selectedIndex >= 0) {
        context.strokeStyle = '#e0744999'; context.lineWidth = 1 / view.scale; context.beginPath()
        for (const edge of filteredEdges) if (edge[0] === selectedIndex || edge[1] === selectedIndex) {
          const source = positions[edge[0]], target = positions[edge[1]]
          context.moveTo(source.x, source.y); context.lineTo(target.x, target.y)
        }
        context.stroke()
      }
      for (const kind of ['user', 'movie', 'genre']) {
        context.fillStyle = colors[kind]; context.beginPath()
        nodes.forEach((node, index) => {
          if (node.kind !== kind || !visible[index]) return
          const point = positions[index], radius = kind === 'genre' ? 7 : 2.8
          context.moveTo(point.x + radius, point.y); context.arc(point.x, point.y, radius, 0, Math.PI * 2)
        })
        context.fill()
      }
      const selected = selectedIndex >= 0 ? positions[selectedIndex] : undefined
      if (selected) {
        context.strokeStyle = '#eb633d'; context.lineWidth = 2 / view.scale; context.beginPath()
        context.arc(selected.x, selected.y, 7 / view.scale, 0, Math.PI * 2); context.stroke()
      }
      let labels = 0
      context.font = `${12 / view.scale}px sans-serif`
      context.fillStyle = getComputedStyle(element).color
      nodes.forEach((node, index) => {
        if (!visible[index] || (index !== selectedIndex && view.scale < (node.kind === 'genre' ? 0.8 : 2))) return
        const point = positions[index], x = point.x * view.scale + view.x, y = point.y * view.scale + view.y
        if (x < 0 || y < 0 || x > view.width || y > view.height || labels++ > 120) return
        context.fillText(node.label.slice(0, 36), point.x + 10 / view.scale, point.y - 9 / view.scale)
      })
    }
    paint.current = () => { if (!pending) pending = requestAnimationFrame(draw) }
    const observer = new ResizeObserver(() => {
      const bounds = element.getBoundingClientRect(), ratio = window.devicePixelRatio || 1
      element.width = Math.round(bounds.width * ratio); element.height = Math.round(bounds.height * ratio)
      const first = viewport.current.width === 1
      viewport.current.width = bounds.width; viewport.current.height = bounds.height
      if (first) fit()
      else paint.current()
    })
    observer.observe(element)
    const wheel = (event: WheelEvent) => {
      event.preventDefault()
      const bounds = element.getBoundingClientRect()
      magnify(Math.exp(-event.deltaY * 0.0015), event.clientX - bounds.left, event.clientY - bounds.top)
    }
    element.addEventListener('wheel', wheel, { passive: false })
    paint.current()
    return () => { observer.disconnect(); element.removeEventListener('wheel', wheel); cancelAnimationFrame(pending) }
  }, [nodes, positions, raster, filteredEdges, visible, selectedIndex])

  useEffect(() => {
    if (selectedIndex < 0) return
    const view = viewport.current, point = positions[selectedIndex]
    const minimum = Math.min(view.width, view.height) / (world + 80)
    view.scale = Math.max(view.scale, minimum * 5)
    view.x = view.width / 2 - point.x * view.scale; view.y = view.height / 2 - point.y * view.scale
    setZoom(Math.round(view.scale / minimum * 100)); paint.current()
  }, [selectedIndex, positions])

  return <section className="full-graph-display" aria-label="完整知识图谱展示">
    <div className="graph-filters">
      {(['user', 'movie', 'genre'] as const).map((kind, index) => <label key={kind}><input type="checkbox" checked={visibleKinds[kind]} onChange={event => setVisibleKinds({ ...visibleKinds, [kind]: event.target.checked })} />{['用户', '电影', '类型'][index]} {nodes.filter(node => node.kind === kind).length.toLocaleString()}</label>)}
      <label><input type="checkbox" checked={ratings} onChange={event => setRatings(event.target.checked)} />评分关系</label>
      <label><input type="checkbox" checked={genreEdges} onChange={event => setGenreEdges(event.target.checked)} />类型关系</label>
      <label>最低评分 <select aria-label="最低评分" value={minimumRating} onChange={event => setMinimumRating(Number(event.target.value))}>{[1, 2, 3, 4, 5].map(value => <option key={value}>{value}</option>)}</select></label>
    </div>
    <div className="graph-zoom"><button onClick={() => magnify(1.5)} aria-label="放大图谱">＋</button><button onClick={() => magnify(1 / 1.5)} aria-label="缩小图谱">－</button><button onClick={fit}>适应全图</button><span>{zoom}% · 当前显示 {visible.filter(Boolean).length.toLocaleString()} 个节点 / {filteredEdges.length.toLocaleString()} 条关系</span></div>
    <canvas ref={canvas} className="complete-graph-canvas" role="img" aria-label={`完整图谱：${nodes.length} 个节点、${edges.length} 条关系。可滚轮缩放、拖动，使用搜索定位和查看详情。`}
      onPointerDown={event => { event.currentTarget.setPointerCapture(event.pointerId); pointer.current = { x: event.clientX, y: event.clientY, startX: event.clientX, startY: event.clientY, dragged: false } }}
      onPointerMove={event => {
        const drag = pointer.current
        if (!drag) return
        if (Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) > 4) drag.dragged = true
        viewport.current.x += event.clientX - drag.x; viewport.current.y += event.clientY - drag.y
        drag.x = event.clientX; drag.y = event.clientY; paint.current()
      }}
      onPointerCancel={() => { pointer.current = null }}
      onPointerUp={event => {
        const drag = pointer.current; pointer.current = null
        if (!drag || drag.dragged) return
        const bounds = event.currentTarget.getBoundingClientRect(), view = viewport.current
        const point = { x: (event.clientX - bounds.left - view.x) / view.scale, y: (event.clientY - bounds.top - view.y) / view.scale }
        let nearest = -1, distance = 9 / view.scale
        positions.forEach((position, index) => { const gap = Math.hypot(point.x - position.x, point.y - position.y); if (visible[index] && gap < distance) { nearest = index; distance = gap } })
        if (nearest >= 0) onSelectRef.current(nodes[nearest].id)
      }} />
    <p className="graph-caption">所有节点均已加载：紫色为用户，绿色为电影，黄色为类型。滚轮缩放、拖动平移；点击节点高亮关联。空间位置仅用于展示，不代表算法距离。无训练评分的用户也保留在全图中。</p>
  </section>
}
