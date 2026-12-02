import { useEffect, useMemo, useRef, useState } from 'react'
import type { OverviewEdge, OverviewNode } from './GraphCanvas.js'

type Position = { x: number; y: number }
const colors: Record<string, string> = { user: '#7168bd', movie: '#4d9685', genre: '#c59b4b' }

export function GraphLayered({ nodes, edges, version, selectedId, focusId, onSelect, onExpand, onRelation }: {
  nodes: OverviewNode[]; edges: OverviewEdge[]; selectedId?: string; focusId?: string
  version: string
  onSelect: (identifier: string) => void; onExpand: (identifier: string) => void; onRelation: (index: number) => void
}) {
  const [userLimit, setUserLimit] = useState(5)
  const [movieLimit, setMovieLimit] = useState(48)
  const [transform, setTransform] = useState({ scale: 1, x: 0, y: 0 })
  const [hovered, setHovered] = useState<number>()
  const drag = useRef<{ x: number; y: number; moved: boolean } | null>(null)
  const scroll = useRef<HTMLDivElement>(null)
  const index = useMemo(() => {
    const moviesByUser = new Map<number, OverviewEdge[]>()
    const usersByMovie = new Map<number, number[]>()
    const moviesByGenre = new Map<number, number[]>()
    const positions = new Map(nodes.map((node, position) => [node.id, position]))
    edges.forEach(edge => {
      if (edge[2]) {
        const movies = moviesByUser.get(edge[0]) || []; movies.push(edge); moviesByUser.set(edge[0], movies)
        const users = usersByMovie.get(edge[1]) || []; users.push(edge[0]); usersByMovie.set(edge[1], users)
      } else {
        const movies = moviesByGenre.get(edge[1]) || []; movies.push(edge[0]); moviesByGenre.set(edge[1], movies)
      }
    })
    return { moviesByUser, usersByMovie, moviesByGenre, positions }
  }, [nodes, edges])
  useEffect(() => {
    setUserLimit(5); setMovieLimit(48); setTransform({ scale: 1, x: 0, y: 0 })
    scroll.current?.scrollTo(0, 0)
  }, [focusId])
  useEffect(() => {
    const element = scroll.current!
    const wheel = (event: WheelEvent) => { if (event.ctrlKey) { event.preventDefault(); zoom(event.deltaY < 0 ? 1.1 : 1 / 1.1) } }
    element.addEventListener('wheel', wheel, { passive: false })
    return () => element.removeEventListener('wheel', wheel)
  }, [])

  const scene = useMemo(() => {
    const center = focusId ? index.positions.get(focusId) : undefined
    const users: number[] = [], movies = new Set<number>()
    if (center !== undefined && nodes[center].kind === 'user') users.push(center)
    if (center !== undefined && nodes[center].kind === 'movie') movies.add(center)
    if (center !== undefined && nodes[center].kind === 'genre') {
      for (const movie of (index.moviesByGenre.get(center) || []).slice(0, movieLimit)) movies.add(movie)
    }
    const related = new Map<number, number>()
    const seedMovies = users.length ? (index.moviesByUser.get(users[0]) || []).map(edge => edge[1]) : [...movies]
    for (const movie of seedMovies) for (const user of index.usersByMovie.get(movie) || []) related.set(user, (related.get(user) || 0) + 1)
    const candidates = related.size ? [...related].sort((left, right) => right[1] - left[1] || left[0] - right[0]).map(item => item[0])
      : center === undefined ? nodes.map((node, position) => node.kind === 'user' && index.moviesByUser.has(position) ? position : -1).filter(position => position >= 0) : []
    if (center === undefined || nodes[center].kind !== 'user' || seedMovies.length) {
      for (const user of candidates) if (users.length < userLimit && !users.includes(user)) users.push(user)
    }
    const lists = users.map(user => [...(index.moviesByUser.get(user) || [])].sort((left, right) => right[2] - left[2] || right[3] - left[3]))
    if (center === undefined || nodes[center].kind !== 'genre') {
      const maximum = Math.max(0, ...lists.map(list => list.length))
      for (let position = 0; position < maximum && movies.size < movieLimit; position++) {
        for (const list of lists) if (list[position] && movies.size < movieLimit) movies.add(list[position][1])
      }
    }
    const genres = new Set<number>()
    if (center !== undefined && nodes[center].kind === 'genre') genres.add(center)
    edges.forEach(edge => { if (!edge[2] && movies.has(edge[0])) genres.add(edge[1]) })
    const selected = new Set([...users, ...movies, ...genres])
    const relations: { edge: OverviewEdge; index: number }[] = []
    edges.forEach((edge, position) => { if (selected.has(edge[0]) && selected.has(edge[1])) relations.push({ edge, index: position }) })
    const orderedMovies = [...movies].sort((left, right) => nodes[left].label.localeCompare(nodes[right].label))
    const orderedGenres = [...genres].sort((left, right) => nodes[left].label.localeCompare(nodes[right].label))
    const height = Math.max(620, Math.ceil(orderedMovies.length / 2) * 25 + 130, users.length * 55 + 130)
    const positions = new Map<number, Position>()
    users.forEach((node, order) => positions.set(node, { x: 135, y: 95 + order * (height - 190) / Math.max(1, users.length - 1) }))
    const rows = Math.ceil(orderedMovies.length / 2)
    orderedMovies.forEach((node, order) => positions.set(node, { x: order < rows ? 420 : 655, y: 85 + order % rows * (height - 170) / Math.max(1, rows - 1) }))
    orderedGenres.forEach((node, order) => positions.set(node, { x: 940, y: 95 + order * (height - 190) / Math.max(1, orderedGenres.length - 1) }))
    return { selected, relations, positions, users, movies: orderedMovies, genres: orderedGenres, height }
  }, [nodes, edges, index, focusId, userLimit, movieLimit])
  const active = hovered ?? (selectedId ? index.positions.get(selectedId) : undefined)
  function exportScene() {
    const selected = [...scene.selected]
    const positions = new Map(selected.map((node, order) => [node, order]))
    const blob = new Blob([JSON.stringify({ graph_version: version, scope: '当前关联视图，完整图谱可另行导出', nodes: selected.map(node => nodes[node]),
      edge_fields: ['source_index', 'target_index', 'rating', 'timestamp'],
      edges: scene.relations.map(({ edge }) => [positions.get(edge[0]), positions.get(edge[1]), edge[2], edge[3]]) })], { type: 'application/json' })
    const url = URL.createObjectURL(blob), anchor = document.createElement('a')
    anchor.href = url; anchor.download = 'movielens-current-subgraph.json'; anchor.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  function zoom(factor: number) {
    setTransform(previous => { const scale = Math.max(0.5, Math.min(4, previous.scale * factor)); return { scale, x: 560 - (560 - previous.x) * scale / previous.scale, y: 310 - (310 - previous.y) * scale / previous.scale } })
  }
  return <section className="layered-graph-display" aria-label="用户电影类型分栏图谱">
    <div className="layered-summary"><span>当前视图 {scene.selected.size} 个节点 · {scene.relations.length} 条关系{focusId ? ` · 以 ${focusId} 为中心` : ' · 默认关联视图'}</span><div className="graph-legend"><span><i style={{ background: colors.user }} />用户</span><span><i style={{ background: colors.movie }} />电影</span><span><i style={{ background: colors.genre }} />类型</span></div></div>
    <div className="layered-controls"><button onClick={() => zoom(1.2)} aria-label="放大关联视图">＋</button><button onClick={() => zoom(1 / 1.2)} aria-label="缩小关联视图">－</button><button onClick={() => { setTransform({ scale: 1, x: 0, y: 0 }); scroll.current?.scrollTo(0, 0) }}>重置视图</button><button onClick={exportScene}>导出当前子图</button><button onClick={() => setUserLimit(value => Math.min(nodes.length, value + 5))}>显示更多用户</button><button onClick={() => setMovieLimit(value => Math.min(nodes.length, value + 48))}>显示更多电影</button></div>
    <div className="layered-graph-scroll" ref={scroll}>
      <svg className="layered-graph-svg" viewBox={`0 0 1120 ${scene.height}`} style={{ height: `${scene.height}px` }} role="img" aria-label="用户在左、电影在中、类型在右的关联图谱"
        onPointerDown={event => { if (event.target instanceof Element && event.target.closest('[data-graph-node], [data-graph-edge]')) return; event.currentTarget.setPointerCapture(event.pointerId); drag.current = { x: event.clientX, y: event.clientY, moved: false } }}
        onPointerMove={event => { const previous = drag.current; if (!previous) return; const ratio = 1120 / event.currentTarget.getBoundingClientRect().width; const dx = event.clientX - previous.x, dy = event.clientY - previous.y; previous.moved = previous.moved || Math.abs(dx) + Math.abs(dy) > 2; setTransform(value => ({ ...value, x: value.x + dx * ratio, y: value.y + dy * ratio })); previous.x = event.clientX; previous.y = event.clientY }}
        onPointerUp={() => { drag.current = null }} onPointerCancel={() => { drag.current = null }}>
        <g transform={`translate(${transform.x} ${transform.y}) scale(${transform.scale})`}>
          <g className="layered-column-labels"><text x="135" y="35">用户</text><text x="535" y="35">电影</text><text x="940" y="35">类型</text></g>
          {scene.relations.map(({ edge, index: position }) => {
            const source = scene.positions.get(edge[0])!, target = scene.positions.get(edge[1])!
            const highlighted = active !== undefined && (edge[0] === active || edge[1] === active)
            return <line key={position} data-graph-edge={position} x1={source.x} y1={source.y} x2={target.x} y2={target.y} className={highlighted ? 'selected-edge' : active === undefined ? '' : 'muted-edge'} onClick={() => onRelation(position)}><title>{nodes[edge[0]].label} → {nodes[edge[1]].label}{edge[2] ? ` · 评分 ${edge[2]}` : ' · 电影类型'}</title></line>
          })}
          {[...scene.selected].map(position => {
            const node = nodes[position], point = scene.positions.get(position)!, selected = node.id === selectedId
            return <g key={node.id} className="layered-node" data-graph-node={node.id} role="button" tabIndex={0} aria-label={node.id}
              onClick={() => onSelect(node.id)} onDoubleClick={() => onExpand(node.id)} onMouseEnter={() => setHovered(position)} onMouseLeave={() => setHovered(undefined)}
              onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); onSelect(node.id) } if (event.key === ' ') { event.preventDefault(); onExpand(node.id) } }}>
              <circle cx={point.x} cy={point.y} r={selected ? 11 : node.kind === 'movie' ? 5.5 : 7.5} fill={colors[node.kind]} stroke="var(--bg)" strokeWidth="2" />
              <text x={point.x + 13} y={point.y + 4} className={selected ? 'selected-node-label' : ''}>{node.label.length > 30 ? node.label.slice(0, 29) + '…' : node.label}</text>
              <title>{node.id} · {node.label} · 单击查看详情，双击展开关联</title>
            </g>
          })}
        </g>
      </svg>
    </div>
    <p className="graph-caption">拖动画布平移，使用 ＋ / － 缩放；单击节点或连线查看详情，双击节点展开关联。这里只控制当前画面的数量，全部用户和电影仍可搜索；可增加显示数量或切换全量分栏。</p>
  </section>
}
