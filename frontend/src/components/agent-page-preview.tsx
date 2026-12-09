import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { Alert, Modal, Segmented, Spin } from 'antd';
import { request, type ApiData } from '../api';
import { modalFocus } from './modal-focus';

const SLIDE_WIDTH = 1280, SLIDE_HEIGHT = 720;
type View = 'after' | 'before' | 'split';

/** A slide rendered at its design size and scaled to the available width. Scripts run sandboxed. */
function SlideFrame({ html, label }: { html: string; label: string }) {
  const box = useRef<HTMLDivElement>(null);
  const [scale, setScale] = useState(0.5);
  useLayoutEffect(() => {
    const node = box.current;
    if (!node) return;
    const fit = () => setScale(node.clientWidth / SLIDE_WIDTH || 0.5);
    fit();
    const observer = new ResizeObserver(fit); observer.observe(node);
    return () => observer.disconnect();
  }, []);
  return <figure className="pa-preview-frame">
    <div ref={box} className="pa-preview-stage" style={{ height: SLIDE_HEIGHT * scale }}>
      <iframe title={label} sandbox="allow-scripts" srcDoc={html} style={{ width: SLIDE_WIDTH, height: SLIDE_HEIGHT, transform: `scale(${scale})` }} />
    </div>
    <figcaption>{label}</figcaption>
  </figure>;
}

/**
 * Before/after preview of the pages a project-agent task changed. Each page's HTML is
 * loaded on demand from the preview endpoint (status polling does not carry it).
 */
export function AgentPagePreview({ endpoint, taskId, pages, at, onAt, onClose, footer }: {
  endpoint: string; taskId: string; pages: ApiData[]; at: number | null;
  onAt: (index: number) => void; onClose: () => void; footer?: ReactNode;
}) {
  const [view, setView] = useState<View>('after');
  const [cache, setCache] = useState<Record<string, ApiData>>({});
  const [error, setError] = useState('');
  const key = at === null ? '' : `${taskId}:${at}`;
  const data = key ? cache[key] : undefined;
  useEffect(() => {
    if (at === null || cache[key]) return;
    const controller = new AbortController();
    setError('');
    request(`${endpoint}/${encodeURIComponent(taskId)}/preview/${at}`, 'GET', undefined, controller.signal)
      .then(value => { if (!controller.signal.aborted) setCache(previous => ({ ...previous, [key]: value })); })
      .catch(reason => { if (!controller.signal.aborted) setError((reason as Error).message); });
    return () => controller.abort();
  }, [at, key, endpoint, taskId, cache]);
  const page = pages.find(item => item.slide_index === at);
  const title = page ? `第 ${page.slide_index + 1} 页 · ${page.title || '未命名'}` : '修改预览';
  return <Modal open={at !== null} onCancel={onClose} width={view === 'split' ? 1280 : 1040} centered destroyOnHidden
    title={title} footer={footer} modalRender={modalFocus} className="pa-preview-modal">
    <div className="pa-preview-bar">
      {pages.length > 1 && <Segmented size="small" value={at ?? undefined} onChange={value => onAt(Number(value))}
        options={pages.map(item => ({ value: item.slide_index, label: `第 ${item.slide_index + 1} 页` }))} />}
      <Segmented size="small" value={view} onChange={value => setView(value as View)}
        options={[{ value: 'after', label: '修改后' }, { value: 'before', label: '修改前' }, { value: 'split', label: '并排对比' }]} />
    </div>
    {error && <Alert type="error" showIcon title="预览加载失败" description={error} />}
    {!data && !error && <div className="pa-preview-loading"><Spin /></div>}
    {data && (view === 'split'
      ? <div className="pa-preview-split"><SlideFrame key={`${key}:b`} html={data.before} label="修改前" /><SlideFrame key={`${key}:a`} html={data.after} label="修改后" /></div>
      : <SlideFrame key={`${key}:${view}`} html={view === 'after' ? data.after : data.before} label={view === 'after' ? '修改后' : '修改前'} />)}
  </Modal>;
}
