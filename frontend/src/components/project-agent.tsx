import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from 'react';
import { App, Button, Drawer, Dropdown, Input, Tooltip } from 'antd';
import { BulbOutlined, CheckOutlined, CloseOutlined, DeleteOutlined, DownOutlined, EyeOutlined, FileSearchOutlined, FormOutlined, LoadingOutlined, RightOutlined, StopOutlined, WarningOutlined } from '@ant-design/icons';
import { request, type ApiData } from '../api';
import { modalFocus } from './modal-focus';
import { AgentContextControl, readAgentContextSettings } from './agent-context';
import { AgentPagePreview } from './agent-page-preview';
import { nativeSelectIsOpen } from './native-controls';
import './project-agent.css';

const LIVE = ['pending', 'queued', 'running'];
const LINK = /^\/(projects\/[^?#]+\/(todo|edit|fullscreen)|image-gallery\?tab=sources&project=)/;
const EXAMPLES = [
  { text: '检查所选页之间有没有重复或矛盾的内容', edit: false },
  { text: '统一所选页的标题语气，改成结论先行', edit: true },
  { text: '把所选页的正文精简成面向管理层的版本', edit: true },
];
const MAX_PAGES = 10;
// "thought" is the provider's reasoning; "message" is text the model wrote between tool calls.
type Thought = { type: 'thought' | 'message'; text: string; page?: number; live?: boolean };
const isThought = (step: unknown): step is Thought => !!step && typeof step === 'object' && ['thought', 'message'].includes((step as Thought).type) && typeof (step as Thought).text === 'string';
const thoughtSegments = (text: string) => text.split(/(?<=[。！？!?；;])|(?<=\.)\s+|\n+/).map(part => part.replace(/^[#>*\-\s]+/, '').trim()).filter(Boolean);

/**
 * Collapsed reasoning as a single scrolling line: the current sentence grows in place and
 * the track slides up when the next one starts. A thought that arrives whole while the
 * task runs is played through quickly; finished history just shows its last sentence.
 */
function ThoughtTicker({ text, live, animate }: { text: string; live: boolean; animate: boolean }) {
  const segments = useMemo(() => thoughtSegments(text), [text]);
  const last = Math.max(0, segments.length - 1);
  const [index, setIndex] = useState(() => animate ? Math.max(0, last - 5) : last);
  useEffect(() => {
    if (live || !animate) { setIndex(last); return; }
    const timer = setInterval(() => setIndex(value => { if (value >= last) { clearInterval(timer); return last; } return value + 1; }), 450);
    return () => clearInterval(timer);
  }, [last, live, animate]);
  const track = useRef<HTMLSpanElement>(null);
  // Show the newest words only once the growing sentence no longer fits.
  useLayoutEffect(() => {
    const line = track.current?.children[last] as HTMLElement | undefined;
    if (line) line.classList.toggle('is-overflow', live && line.scrollWidth > line.clientWidth + 1);
  }, [text, live, last]);
  return <span className="pa-ticker" style={{ '--ticker-index': Math.min(index, last) } as CSSProperties}>
    <span className="pa-ticker-track" ref={track}>{segments.map((segment, i) => <span key={i} className={`pa-ticker-line${live && i === last ? ' is-live' : ''}`}>{segment}</span>)}</span>
  </span>;
}
const same = (a: number[], b: number[]) => a.length === b.length && a.every((value, index) => value === b[index]);

type PanelProps = { projectId: string; active: boolean; selection?: number[]; current?: number; onReload?: () => void };

/** Project-scope assistant: questions about the whole deck, and batch edits of chosen pages that are previewed before saving. */
export function ProjectAgentPanel({ projectId, active: visible, selection, current, onReload }: PanelProps) {
  const { modal, message } = App.useApp();
  const [instruction, setInstruction] = useState(''), [indices, setIndices] = useState<number[]>([]);
  const [task, setTask] = useState<ApiData | null>(null), [error, setError] = useState('');
  // A cleared conversation hides the last task and starts the next one without its history.
  // Persisted per project so a reload does not bring the cleared conversation back.
  const clearedKey = `landppt.projectAgent.cleared.${projectId}`;
  const [detached, setDetached] = useState<string | null>(() => { try { return localStorage.getItem(clearedKey); } catch { return null; } });
  const [scope, setScope] = useState<ApiData | null>(null);
  const [loading, setLoading] = useState(false), [pending, setPending] = useState(false), [refresh, setRefresh] = useState(0);
  const [stepsOpen, setStepsOpen] = useState(false), [diffOpen, setDiffOpen] = useState<number | null>(null), [pickerOpen, setPickerOpen] = useState(false), [previewAt, setPreviewAt] = useState<number | null>(null), [openThoughts, setOpenThoughts] = useState<Set<number>>(() => new Set());
  const scopeRevision = useRef(''), locked = useRef(false), mounted = useRef(true), followed = useRef<number[] | null>(null);
  const log = useRef<HTMLDivElement>(null);
  // Thoughts first seen while streaming should not replay when they finish.
  const streamedThoughts = useRef(new Set<string>());
  const endpoint = `/api/projects/${encodeURIComponent(projectId)}/agent`;
  const running = !!task && LIVE.includes(task.status);
  const shown = task && task.task_id !== detached ? task : null;
  const result = shown?.result || {};
  const changes: ApiData[] = Array.isArray(result.pages) ? result.pages : [];
  const trace: (string | Thought)[] = Array.isArray(result.steps) ? result.steps.filter((step: unknown) => typeof step === 'string' || isThought(step)) : [];
  const steps = trace.filter((step): step is string => typeof step === 'string');
  const pageCount = scope?.pages?.length || 0;
  const busy = running || pending || loading;
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => {
    if (!visible) return;
    const controller = new AbortController(); let timer: ReturnType<typeof setTimeout>;
    setLoading(true); setError('');
    async function poll() {
      try {
        const value = await request(endpoint, 'GET', undefined, controller.signal);
        if (controller.signal.aborted) return;
        if (!value.context || typeof value.context.revision !== 'string' || !Array.isArray(value.context.pages)) throw new Error('项目页面范围不完整，请刷新重试');
        if (value.context.revision !== scopeRevision.current) {
          if (scopeRevision.current) void message.info('项目已更新，页面范围已重置；要求草稿已保留');
          setScope(value.context); scopeRevision.current = value.context.revision; setIndices([]); followed.current = null;
        }
        setTask(value.task); setError(''); setLoading(false);
        if (value.task && LIVE.includes(value.task.status)) timer = setTimeout(poll, 1200);
      } catch (reason) { if (!controller.signal.aborted) { setError((reason as Error).message); setLoading(false); } }
    }
    void poll(); return () => { controller.abort(); clearTimeout(timer); };
  }, [visible, endpoint, refresh, message]);
  // Follow the editor's slide-rail selection until the user edits the scope by hand.
  useEffect(() => {
    if (!selection || !scope || running) return;
    const next = selection.filter(index => index < pageCount).slice(0, MAX_PAGES);
    if (followed.current && !same(followed.current, indices)) return;
    if (!same(next, indices)) setIndices(next);
    followed.current = next;
  }, [selection, scope, pageCount, running, indices]);
  useEffect(() => { if (running) setStepsOpen(true); else if (task?.status === 'completed') setStepsOpen(false); }, [running, task?.status]);
  useEffect(() => { const node = log.current; if (node) node.scrollTop = node.scrollHeight; }, [steps.length, task?.status, changes.length, error]);

  async function start() {
    if (locked.current || !instruction.trim() || busy || !scope) return;
    locked.current = true; setPending(true); setError('');
    try {
      const value = await request(endpoint, 'POST', { instruction: instruction.trim(), indices, project_revision: scope.revision, previous_task_id: shown?.task_id || undefined, context_window: readAgentContextSettings().window, compact_threshold: readAgentContextSettings().threshold });
      if (mounted.current) { setTask({ task_id: value.task_id, status: 'pending', instruction: instruction.trim(), result: {} }); setInstruction(''); setDiffOpen(null); setOpenThoughts(new Set()); setRefresh(value => value + 1); }
    } catch (reason) { if (mounted.current) setError((reason as Error).message); }
    finally { locked.current = false; if (mounted.current) setPending(false); }
  }
  async function cancel() {
    if (locked.current || !task) return;
    locked.current = true; setPending(true);
    try { await request(`${endpoint}/${encodeURIComponent(task.task_id)}/cancel`, 'POST'); if (mounted.current) setRefresh(value => value + 1); }
    catch (reason) { if (mounted.current) setError((reason as Error).message); }
    finally { locked.current = false; if (mounted.current) setPending(false); }
  }
  /** Hide the last task and start the next request without its history (nothing is deleted). */
  function clearConversation() {
    if (!task || running) return;
    const clear = () => {
      setDetached(task.task_id);
      try { localStorage.setItem(clearedKey, task.task_id); } catch { /* storage unavailable */ }
      setOpenThoughts(new Set()); setDiffOpen(null); setPreviewAt(null); setError('');
    };
    if (changes.length && !result.applied && task.status === 'completed') {
      modal.confirm({ title: '清空会话历史？', content: `还有 ${changes.length} 页修改预览未应用，清空后将无法再应用。下一次请求不会带上之前的对话。`, okText: '清空', okButtonProps: { danger: true }, cancelText: '取消', modalRender: modalFocus, onOk: clear });
      return;
    }
    clear();
  }

  function apply() {
    modal.confirm({ title: `应用这 ${changes.length} 页修改？`, content: '只更新页面画面，大纲和讲稿不变。任一页冲突时整批不保存。', okText: '应用', cancelText: '再看看', modalRender: modalFocus,
      onOk: async () => {
        if (locked.current || !task) return;
        locked.current = true; setPending(true); setError('');
        try { await request(`${endpoint}/${encodeURIComponent(task.task_id)}/apply`, 'POST'); if (mounted.current) { setRefresh(value => value + 1); void message.success(`已保存 ${changes.length} 页修改`); } }
        catch (reason) { if (mounted.current) setError((reason as Error).message); throw reason; }
        finally { locked.current = false; if (mounted.current) setPending(false); }
      },
    });
  }

  const state = running ? 'running' : task?.status === 'completed' ? 'done' : 'failed';
  const statusText = running ? (task?.cancel_requested ? '正在停止…' : steps[steps.length - 1] || '排队中…')
    : task?.status === 'completed' ? '已完成' : task?.status === 'cancelled' ? '已停止' : '未完成';
  const pageLabel = (index: number) => `第 ${index + 1} 页`;
  const pages: ApiData[] = scope?.pages || [];
  const titleOf = (index: number) => pages.find(page => page.index === index)?.title || '未命名';
  const allIndices = pages.map(page => Number(page.index));
  const allSelected = allIndices.length > 0 && same(allIndices, indices);
  const hasCurrent = current !== undefined && current >= 0 && current < pages.length;
  function pick(keys: string[]) {
    const next = keys.filter(key => !key.startsWith('@')).map(Number).sort((a, b) => a - b);
    if (next.length > MAX_PAGES) { void message.warning(`一次最多 ${MAX_PAGES} 页`); return; }
    setIndices(next);
  }
  return <div className="pa-panel" data-picker-open={pickerOpen || undefined}>
    <div className="pa-log" ref={log} aria-live="polite">
      {!shown && <div className="pa-empty">
        <div className="pa-intro">
          <strong>多页助手</strong>
          <p>对多页做统一检查和修改。修改会先生成逐页预览，确认后才保存。</p>
        </div>
        <section className="pa-scope-card" aria-label="作用范围">
          <header><span>作用范围</span><em>{indices.length ? `${indices.length} / ${MAX_PAGES} 页` : '未选页面'}</em></header>
          {indices.length
            ? <ol>{indices.map(index => <li key={index}><b>{index + 1}</b><span>{titleOf(index)}</span></li>)}</ol>
            : <p>在左侧缩略图 Ctrl+点击多选，或点下方「范围」选择。不选页面时只回答项目问题，不修改页面。</p>}
        </section>
        <div className="pa-suggest">
          <span>试试</span>
          {EXAMPLES.map(item => <button key={item.text} type="button" onClick={() => setInstruction(item.text)}>
            {item.edit ? <FormOutlined aria-hidden /> : <FileSearchOutlined aria-hidden />}<span>{item.text}</span>
          </button>)}
        </div>
      </div>}
      {shown && task && <>
        <div className="pa-user">{task.instruction}</div>
        <div className={`pa-run is-${state}`}>
          <button type="button" className="pa-status" aria-expanded={stepsOpen} disabled={!trace.length} onClick={() => setStepsOpen(value => !value)}>
            {state === 'running' ? <LoadingOutlined aria-hidden /> : state === 'done' ? <CheckOutlined aria-hidden /> : <WarningOutlined aria-hidden />}
            <span className="pa-status-text">{statusText}</span>
            {!running && steps.length > 0 && <span className="pa-count">{steps.length} 步</span>}
            {trace.length > 0 && (stepsOpen ? <DownOutlined className="pa-caret" aria-hidden /> : <RightOutlined className="pa-caret" aria-hidden />)}
          </button>
          {stepsOpen && <ol className="pa-steps">{trace.map((step, index) => {
            if (typeof step === 'string') return <li key={index} className={running && index === trace.length - 1 ? 'is-running' : ''}>{step}</li>;
            if (step.type === 'message') return <li key={index} className="pa-message">
              {step.page !== undefined && <span className="pa-thought-page">第 {step.page + 1} 页</span>}{step.text}
            </li>;
            const open = openThoughts.has(index);
            return <li key={index} className={`pa-thought${open ? ' is-open' : ''}`}>
              <button type="button" aria-expanded={open} onClick={() => setOpenThoughts(previous => { const next = new Set(previous); if (open) next.delete(index); else next.add(index); return next; })}>
                <BulbOutlined aria-hidden /><span className="pa-thought-label">思考</span>
                {step.page !== undefined && <span className="pa-thought-page">第 {step.page + 1} 页</span>}
                {(() => {
                  const key = `${task.task_id}:${index}`;
                  if (step.live) streamedThoughts.current.add(key);
                  return <ThoughtTicker text={step.text} live={!!step.live} animate={running && !step.live && !streamedThoughts.current.has(key)} />;
                })()}
                {open ? <DownOutlined className="pa-caret" aria-hidden /> : <RightOutlined className="pa-caret" aria-hidden />}
              </button>
              {open && <p>{step.text}</p>}
            </li>;
          })}</ol>}
          {task.error && <p className="pa-error">{result.error || task.error}</p>}
          {result.summary && <p className="pa-summary">{result.summary}</p>}
          {!!changes.length && <ul className="pa-changes">{changes.map(page => {
            const open = diffOpen === page.slide_index;
            return <li key={page.slide_index}>
              <div className="pa-change-head">
                <button type="button" aria-expanded={open} onClick={() => setDiffOpen(open ? null : page.slide_index)}>
                  {open ? <DownOutlined className="pa-caret" aria-hidden /> : <RightOutlined className="pa-caret" aria-hidden />}
                  <span className="pa-change-page">{pageLabel(page.slide_index)}</span><span className="pa-change-title">{page.title || '未命名'}</span>
                </button>
                <Tooltip title="预览修改前后"><button type="button" className="pa-change-preview" aria-label={`预览${pageLabel(page.slide_index)}`} onClick={() => setPreviewAt(page.slide_index)}><EyeOutlined aria-hidden /></button></Tooltip>
              </div>
              {open && <>{page.summary && <p>{page.summary}</p>}<pre>{page.diff || '页面画面已修改'}</pre></>}
            </li>;
          })}</ul>}
          <div className="pa-actions">
            {!!changes.length && <Button size="small" icon={<EyeOutlined aria-hidden />} onClick={() => setPreviewAt(changes[0].slide_index)}>预览</Button>}
            {!!changes.length && (result.applied
              ? <><span className="pa-applied"><CheckOutlined aria-hidden /> 已保存{onReload ? '' : '，重新打开编辑器可查看'}</span>{onReload && <Button size="small" onClick={onReload}>刷新编辑器</Button>}</>
              : <Button size="small" type="primary" loading={pending} disabled={running || loading || task.status !== 'completed' || task.cancel_requested} onClick={apply}>应用 {changes.length} 页修改</Button>)}
            {result.link && LINK.test(result.link) && <Button size="small" href={result.link}>前往相关页面</Button>}
          </div>
        </div>
      </>}
      {error && <p className="pa-error" role="alert">{error}</p>}
    </div>
    {shown && !!changes.length && <AgentPagePreview endpoint={endpoint} taskId={shown.task_id} pages={changes} at={previewAt} onAt={setPreviewAt} onClose={() => setPreviewAt(null)}
      footer={result.applied
        ? <span className="pa-applied"><CheckOutlined aria-hidden /> 已保存</span>
        : <Button type="primary" loading={pending} disabled={running || loading || shown.status !== 'completed' || shown.cancel_requested} onClick={apply}>应用 {changes.length} 页修改</Button>} />}
    <div className="pa-composer">
      <Input.TextArea aria-label="项目助手要求" variant="borderless" autoSize={{ minRows: 2, maxRows: 6 }} maxLength={8000} disabled={busy} value={instruction}
        onChange={event => setInstruction(event.target.value)} placeholder={indices.length ? `要对这 ${indices.length} 页做什么？` : '问问这个项目，或先选择页面再修改…'}
        onKeyDown={event => { if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); void start(); } }} />
      <div className="pa-composer-foot">
        <Dropdown trigger={['click']} disabled={busy || !pages.length} open={pickerOpen} onOpenChange={(open, info) => { if (info.source === 'trigger') setPickerOpen(open); }}
          menu={{ selectable: true, multiple: true, selectedKeys: indices.map(String), className: 'pa-page-menu',
            onSelect: ({ key, selectedKeys }) => {
              if (key === '@current') { if (hasCurrent) setIndices([current!]); }
              else if (key === '@all') setIndices(allSelected ? [] : allIndices);
              else pick(selectedKeys);
            },
            onDeselect: ({ selectedKeys }) => pick(selectedKeys),
            items: [
              ...(hasCurrent ? [{ key: '@current', className: 'pa-page-shortcut', label: <span className="pa-page-option"><span>仅当前页</span><em>第 {current! + 1} 页</em></span> }] : []),
              { key: '@all', className: 'pa-page-shortcut', disabled: allIndices.length > MAX_PAGES,
                label: <span className="pa-page-option"><span>{allSelected ? '取消全选' : '全选'}</span><em>{allIndices.length > MAX_PAGES ? `超过 ${MAX_PAGES} 页上限` : `${allIndices.length} 页`}</em></span> },
              { type: 'divider' as const },
              ...pages.map(page => ({ key: String(page.index), label: <span className="pa-page-option"><b>{page.index + 1}</b><span>{page.title || '未命名'}</span></span> })),
            ] }}>
          <button type="button" className="pa-scope-btn" aria-label="项目助手页面范围" data-active={indices.length > 0 || undefined}>
            <span>范围</span><b>{indices.length ? `${indices.length} 页` : '全项目'}</b><DownOutlined aria-hidden />
          </button>
        </Dropdown>
        {indices.length > 0 && !busy && <Tooltip title="清空页面范围"><button type="button" className="pa-scope-clear" aria-label="清空页面范围" onClick={() => setIndices([])}><CloseOutlined aria-hidden /></button></Tooltip>}
        <span className="pa-foot-spacer" />
        <Tooltip title="清空会话历史"><Button type="text" size="small" className="pa-clear-history" aria-label="清空会话历史" icon={<DeleteOutlined aria-hidden />} disabled={running || !shown} onClick={clearConversation} /></Tooltip>
        <AgentContextControl snapshot={result.context} clearDisabled={running || !shown} onClear={clearConversation} />
        {running
          ? <Button size="small" aria-label="停止任务" icon={<StopOutlined aria-hidden />} loading={pending} disabled={task?.cancel_requested} onClick={() => void cancel()}>{task?.cancel_requested ? '停止中' : '停止'}</Button>
          : <Button size="small" type="primary" aria-label="发送" loading={pending} disabled={loading || !instruction.trim()} onClick={() => void start()}>发送</Button>}
      </div>
    </div>
  </div>;
}

/** Stand-alone entry (project overview): the same panel in a narrow drawer. */
export function ProjectAgent({ projectId, disabled = false }: { projectId: string; disabled?: boolean }) {
  const [open, setOpen] = useState(() => new URLSearchParams(location.search).get('agent') === '1');
  const trigger = useRef<HTMLButtonElement>(null);
  return <>
    <Button ref={trigger} disabled={disabled} onClick={() => setOpen(true)}>项目助手</Button>
    <Drawer title="项目助手" open={open} size={440} className="pa-drawer" styles={{ wrapper: { maxWidth: '100vw' }, body: { padding: 0, display: 'flex' } }} onClose={() => setOpen(false)}
      afterOpenChange={value => { if (!value) trigger.current?.focus(); }}
      drawerRender={node => <div style={{ height: '100%' }} onKeyDown={event => { event.stopPropagation(); if (event.key === 'Escape' && !nativeSelectIsOpen(event.target) && !event.currentTarget.querySelector('[data-picker-open]')) setOpen(false); if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') event.preventDefault(); }}>{modalFocus(node, { height: '100%' })}</div>}>
      <ProjectAgentPanel projectId={projectId} active={open} />
    </Drawer>
  </>;
}
