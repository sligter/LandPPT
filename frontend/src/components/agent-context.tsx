import { useEffect, useState } from 'react';
import { Button, Popover, Progress, Segmented } from 'antd';
import { ClearOutlined } from '@ant-design/icons';
import type { ApiData } from '../api';
import './agent-context.css';

/** Context-window settings shared by the page agent (legacy JS) and the project agent. */
export type AgentContextSettings = { window: number; threshold: number };
const STORAGE_KEY = 'landppt.agentContext';
const SETTINGS_EVENT = 'landppt:agent-context-settings';
const DEFAULTS: AgentContextSettings = { window: 128000, threshold: 0.75 };
const WINDOWS = [32000, 128000, 200000, 1000000];
const THRESHOLDS = [0.6, 0.75, 0.9];

export function readAgentContextSettings(): AgentContextSettings {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}');
    return { window: Number(saved.window) || DEFAULTS.window, threshold: Number(saved.threshold) || DEFAULTS.threshold };
  } catch { return { ...DEFAULTS }; }
}

function saveSettings(settings: AgentContextSettings) {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(settings));
  window.dispatchEvent(new CustomEvent(SETTINGS_EVENT, { detail: settings }));
}

export function useAgentContextSettings(): [AgentContextSettings, (next: AgentContextSettings) => void] {
  const [settings, setSettings] = useState(readAgentContextSettings);
  useEffect(() => {
    const sync = () => setSettings(readAgentContextSettings());
    window.addEventListener(SETTINGS_EVENT, sync); window.addEventListener('storage', sync);
    return () => { window.removeEventListener(SETTINGS_EVENT, sync); window.removeEventListener('storage', sync); };
  }, []);
  return [settings, saveSettings];
}

export const formatTokens = (value: number) => value >= 1000000 ? `${+(value / 1000000).toFixed(1)}M` : value >= 1000 ? `${Math.round(value / 1000)}K` : String(value || 0);

/**
 * Compact meter for the composer: shows how full the model context was on the last call,
 * and lets the user pick the window size, the auto-compaction threshold, or clear history.
 */
export function AgentContextControl({ snapshot, onClear, clearDisabled }: { snapshot?: ApiData | null; onClear?: () => void; clearDisabled?: boolean }) {
  const [settings, setSettings] = useAgentContextSettings();
  const [open, setOpen] = useState(false);
  const used = Number(snapshot?.usedTokens) || 0;
  const windowTokens = settings.window;
  const percent = used ? Math.min(100, Math.round(used * 100 / windowTokens)) : 0;
  const level = percent >= settings.threshold * 100 ? 'is-high' : percent >= settings.threshold * 70 ? 'is-mid' : '';
  const compactions = Number(snapshot?.compactions) || 0;
  const content = <div className="agent-context-pop">
    <div className="agent-context-usage">
      <strong>上下文</strong>
      <span>{used ? `约 ${formatTokens(used)} / ${formatTokens(windowTokens)} tokens` : '本轮对话尚未调用模型'}</span>
    </div>
    <Progress percent={percent} size="small" showInfo={false} status={level === 'is-high' ? 'exception' : 'normal'} />
    {compactions > 0 && <p className="agent-context-note">已自动压缩 {compactions} 次{snapshot?.droppedRounds ? `，省略 ${snapshot.droppedRounds} 轮较早的工具调用` : ''}</p>}
    <label>上下文窗口</label>
    <Segmented size="small" block value={settings.window} onChange={value => setSettings({ ...settings, window: Number(value) })}
      options={WINDOWS.map(value => ({ value, label: formatTokens(value) }))} />
    <label>自动压缩阈值</label>
    <Segmented size="small" block value={settings.threshold} onChange={value => setSettings({ ...settings, threshold: Number(value) })}
      options={THRESHOLDS.map(value => ({ value, label: `${Math.round(value * 100)}%` }))} />
    <p className="agent-context-note">超过阈值时先压缩较早的工具结果，仍不够再省略最早的轮次；任务描述和最近 3 轮始终保留。设置对下一次请求生效。</p>
    {onClear && <Button size="small" block icon={<ClearOutlined aria-hidden />} disabled={clearDisabled} onClick={() => { setOpen(false); onClear(); }}>清空对话上下文</Button>}
  </div>;
  return <Popover trigger="click" placement="topRight" open={open} onOpenChange={setOpen} content={content} arrow={false}>
    <button type="button" className={`agent-context-btn ${level}`} aria-label={`上下文用量 ${percent}%，点击管理`}>
      <Progress type="circle" percent={percent} size={14} showInfo={false} strokeWidth={14} />
      <span>{used ? `${percent}%` : '上下文'}</span>
    </button>
  </Popover>;
}
