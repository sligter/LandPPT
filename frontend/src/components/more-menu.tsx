import { useRef } from 'react';
import { Button, Dropdown, type ButtonProps, type MenuProps } from 'antd';
import { MoreOutlined } from '@ant-design/icons';

// One overflow trigger for secondary item actions. Cards and rows keep at
// most one visible primary action; everything else lives here.
export function MoreMenu({ label, items, disabled, loading, type, size, className }: {
  label: string; items: MenuProps['items']; disabled?: boolean; loading?: boolean; type?: ButtonProps['type']; size?: ButtonProps['size']; className?: string;
}) {
  const trigger = useRef<HTMLButtonElement>(null);
  // Item handlers run first; focusing the trigger in the same event lets a
  // dialog they open record it and return focus there when it closes.
  return <Dropdown trigger={['click']} placement="bottomRight" disabled={disabled} menu={{ items, onClick: () => trigger.current?.focus() }} popupRender={menu => <div onKeyDownCapture={event => {
    if (event.key === 'Escape') queueMicrotask(() => trigger.current?.focus());
  }}>{menu}</div>}><Button ref={trigger} className={className} type={type} size={size} aria-label={label} title="更多操作" icon={<MoreOutlined aria-hidden />} loading={loading} disabled={disabled} /></Dropdown>;
}
