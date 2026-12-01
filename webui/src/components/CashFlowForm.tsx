import { useMutation } from '@tanstack/react-query';
import { useState } from 'react';
import { api, type CashFlowPreview } from '../lib/api';
import { money } from '../lib/format';
import { robotLabel } from '../lib/robotLinks';
import type { Robot } from '../lib/types';
import { Card, ErrorBox } from './ui';

const FLOW_TYPES = [
  { value: 'DEPOSIT', label: 'Пополнение' },
  { value: 'WITHDRAWAL', label: 'Снятие' },
  { value: 'DIVIDEND', label: 'Дивиденд / купон' },
  { value: 'VIRTUAL_RESET', label: 'Установить баланс' },
] as const;

function nextClientKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `ui-${crypto.randomUUID()}`;
  }
  return `ui-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

/**
 * Форма предпросмотра и ручного применения операций к виртуальным (paper) роботам.
 */
export function CashFlowForm({ paperRobots, onApplied }: { paperRobots: Robot[]; onApplied: () => void }) {
  const [selectedId, setSelectedId] = useState('');
  const [flowType, setFlowType] = useState<string>('DEPOSIT');
  const [amount, setAmount] = useState('');
  const [note, setNote] = useState('');
  const [clientKey, setClientKey] = useState(nextClientKey);
  const [preview, setPreview] = useState<CashFlowPreview | null>(null);
  const [resultMsg, setResultMsg] = useState('');

  const instanceId = selectedId && paperRobots.some((r) => r.id === selectedId)
    ? selectedId
    : (paperRobots[0]?.id ?? '');
  const numericAmount = Number(amount);
  const validAmount = Number.isFinite(numericAmount) && numericAmount > 0;

  const resetFeedback = () => {
    setPreview(null);
    setResultMsg('');
    setClientKey(nextClientKey());
  };

  const previewMutation = useMutation({
    mutationFn: () => api.previewCashFlow({
      instance_id: instanceId,
      type: flowType,
      amount: numericAmount,
      note: note.trim(),
    }),
    onSuccess: (data) => {
      setPreview(data);
      setResultMsg('');
    },
  });

  const applyMutation = useMutation({
    mutationFn: () => api.applyCashFlow({
      instance_id: instanceId,
      type: flowType,
      amount: numericAmount,
      client_key: clientKey,
      note: note.trim(),
    }),
    onSuccess: (data) => {
      setPreview(null);
      setAmount('');
      setNote('');
      setClientKey(nextClientKey());
      setResultMsg(data.applied
        ? 'Операция применена к виртуальному счёту'
        : `Операция не применена: ${data.reason || 'дубль'}`);
      onApplied();
    },
  });

  if (!paperRobots.length) {
    return (
      <Card title="Виртуальный депозит (бумажные роботы)" className="mb-4">
        <p className="text-xs text-muted">
          Нет активных бумажных роботов. Для LIVE-счетов баланс меняется только у брокера и загружается кнопкой «Опросить счета».
        </p>
      </Card>
    );
  }

  return (
    <Card title="Виртуальный депозит (бумажные роботы)" className="mb-4">
      <div className="grid gap-3 md:grid-cols-4">
        <label className="text-xs">Бумажный робот
          <select className="input mt-1" value={instanceId}
            onChange={(e) => { setSelectedId(e.target.value); resetFeedback(); }}>
            {paperRobots.map((r) => (
              <option key={r.id} value={r.id}>
                {robotLabel(r)} ({money(r.capital)} ₽)
              </option>
            ))}
          </select>
        </label>
        <label className="text-xs">Тип операции
          <select className="input mt-1" value={flowType}
            onChange={(e) => { setFlowType(e.target.value); resetFeedback(); }}>
            {FLOW_TYPES.map((t) => (
              <option key={t.value} value={t.value}>{t.label}</option>
            ))}
          </select>
        </label>
        <label className="text-xs">Сумма, ₽
          <input className="input mt-1" type="number" min="1" step="any" value={amount}
            placeholder="например 50000"
            onChange={(e) => { setAmount(e.target.value); resetFeedback(); }} />
        </label>
        <label className="text-xs">Комментарий (опц.)
          <input className="input mt-1" value={note} placeholder="причина или заметка"
            onChange={(e) => { setNote(e.target.value); resetFeedback(); }} />
        </label>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <button className="btn"
          disabled={!instanceId || !validAmount || previewMutation.isPending || applyMutation.isPending}
          onClick={() => previewMutation.mutate()}>
          {previewMutation.isPending ? 'Расчёт…' : 'Проверить влияние'}
        </button>
        <button className="btn-primary"
          disabled={!instanceId || !validAmount || applyMutation.isPending || (preview !== null && !preview.valid)}
          onClick={() => applyMutation.mutate()}>
          {applyMutation.isPending ? 'Применение…' : 'Применить операцию'}
        </button>
      </div>

      {previewMutation.error && <div className="mt-2"><ErrorBox error={previewMutation.error} /></div>}
      {applyMutation.error && <div className="mt-2"><ErrorBox error={applyMutation.error} /></div>}
      {resultMsg && <p className="mt-2 text-xs text-ok">{resultMsg}</p>}

      {preview && (
        <div className="mt-3 rounded-lg border border-line bg-elevated p-3 text-xs">
          <div className="flex flex-wrap gap-x-6 gap-y-1">
            <span>Баланс: <b className="num">{money(preview.flow.balance_before)} → {money(preview.flow.balance_after)} ₽</b></span>
            <span>Свободно: <b className="num">{money(preview.free_before)} → {money(preview.free_after)} ₽</b></span>
          </div>
          {preview.validation.errors.length > 0 && (
            <p className="mt-2 text-danger">{preview.validation.errors.join('; ')}</p>
          )}
          {preview.validation.warnings.length > 0 && (
            <p className="mt-2 text-warn">{preview.validation.warnings.join('; ')}</p>
          )}
          {preview.impact.length > 0 && (
            <div className="mt-2 grid gap-1 text-[11px] text-muted">
              {preview.impact.map((row) => (
                <div key={row.robot_id} className="flex justify-between">
                  <span>{row.name}</span>
                  <span className="num">{row.old_lots} → {row.new_lots} лотов</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </Card>
  );
}
