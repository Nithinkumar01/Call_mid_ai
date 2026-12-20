/**
 * Small SVG charts for the dashboard (no chart library). Thin marks, rounded bar ends on the
 * baseline, one y-axis, a hover tooltip per period and a table view under every chart, so no
 * value is shown by colour alone. Colours come from the validated reference palette.
 */
import { useState, type ReactNode } from "react";

import { SERIES, shortDate } from "./chartUtils";

const W = 640;
const H = 200;
const PAD = { top: 12, right: 12, bottom: 28, left: 40 };
const plotW = W - PAD.left - PAD.right;
const plotH = H - PAD.top - PAD.bottom;

export interface Series {
  key: string;
  label: string;
  color: string;
}

function niceMax(value: number): number {
  if (value <= 0) return 1;
  const step = 10 ** Math.floor(Math.log10(value));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * step >= value) return m * step;
  return 10 * step;
}

function Axis({ max, unit, labels }: { max: number; unit: string; labels: string[] }) {
  const ticks = [0, max / 2, max];
  const every = Math.max(1, Math.ceil(labels.length / 8));
  const band = plotW / Math.max(1, labels.length);
  return (
    <g fontSize="11" fill="#666666">
      {ticks.map((t) => {
        const y = PAD.top + plotH - (t / max) * plotH;
        return (
          <g key={t}>
            <line x1={PAD.left} x2={W - PAD.right} y1={y} y2={y} stroke="#e5e5e5" strokeWidth="1" />
            <text x={PAD.left - 6} y={y + 4} textAnchor="end">
              {Number.isInteger(t) ? t : t.toFixed(1)}
              {unit}
            </text>
          </g>
        );
      })}
      {labels.map((label, i) =>
        i % every === 0 ? (
          <text key={label} x={PAD.left + band * i + band / 2} y={H - 8} textAnchor="middle">
            {shortDate(label)}
          </text>
        ) : null,
      )}
    </g>
  );
}

function Tooltip({ x, children }: { x: number; children: ReactNode }) {
  const left = `${Math.min(80, Math.max(0, (x / W) * 100 - 10))}%`;
  return (
    <div
      role="status"
      className="pointer-events-none absolute top-0 z-10 rounded-md border border-slate-200 bg-white px-3 py-2 text-xs shadow"
      style={{ left }}
    >
      {children}
    </div>
  );
}

function Legend({ series }: { series: Series[] }) {
  if (series.length < 2) return null;
  return (
    <ul className="flex flex-wrap gap-4 text-xs text-slate-600">
      {series.map((s) => (
        <li key={s.key} className="flex items-center gap-1.5">
          <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: s.color }} />
          {s.label}
        </li>
      ))}
    </ul>
  );
}

export function TableView({ head, rows }: { head: string[]; rows: (string | number)[][] }) {
  return (
    <details className="mt-2 text-xs">
      <summary className="cursor-pointer text-slate-500">Show as table</summary>
      <table className="mt-2 w-full text-left">
        <thead className="text-slate-500">
          <tr>{head.map((h) => <th key={h} className="py-1 pr-3 font-medium">{h}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className="border-t border-slate-100">
              {r.map((c, j) => <td key={j} className="py-1 pr-3">{c}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}

/** Columns per period; several series stack. */
export function ColumnChart({
  title,
  labels,
  series,
  values,
  unit = "",
}: {
  title: string;
  labels: string[];
  series: Series[];
  values: Record<string, number>[];
  unit?: string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const totals = values.map((v) => series.reduce((sum, s) => sum + (v[s.key] ?? 0), 0));
  const max = niceMax(Math.max(0, ...totals));
  const band = plotW / Math.max(1, labels.length);
  const barW = Math.max(2, Math.min(28, band * 0.6));
  return (
    <figure className="relative">
      <Legend series={series} />
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={title} className="w-full" onMouseLeave={() => setHover(null)}>
        <Axis max={max} unit={unit} labels={labels} />
        {values.map((v, i) => {
          const x = PAD.left + band * i + (band - barW) / 2;
          let base = PAD.top + plotH;
          const segments = series.map((s, j) => {
            const h = ((v[s.key] ?? 0) / max) * plotH;
            const gap = j > 0 && h > 0 ? 2 : 0;
            base -= h;
            return h > 0 ? (
              <rect key={s.key} x={x} y={base} width={barW} height={Math.max(0, h - gap)} rx={j === series.length - 1 ? 3 : 0} fill={s.color} />
            ) : null;
          });
          return (
            <g key={labels[i]}>
              {segments}
              <rect
                x={PAD.left + band * i}
                y={PAD.top}
                width={band}
                height={plotH}
                fill={hover === i ? "rgba(0,0,0,0.04)" : "transparent"}
                onMouseEnter={() => setHover(i)}
              />
            </g>
          );
        })}
      </svg>
      {hover !== null && labels[hover] && (
        <Tooltip x={PAD.left + band * hover}>
          <p className="font-medium text-slate-900">{shortDate(labels[hover])}</p>
          {series.map((s) => (
            <p key={s.key} className="text-slate-700">
              <span className="mr-1 inline-block h-2 w-2 rounded-sm" style={{ background: s.color }} />
              {s.label}: {values[hover]?.[s.key] ?? 0}
              {unit}
            </p>
          ))}
        </Tooltip>
      )}
      <TableView
        head={["Period", ...series.map((s) => s.label)]}
        rows={labels.map((l, i) => [l, ...series.map((s) => values[i]?.[s.key] ?? 0)])}
      />
    </figure>
  );
}

/** One line over periods; periods without a value leave a gap. */
export function LineChart({
  title,
  labels,
  values,
  unit = "",
  maxValue,
  detail,
}: {
  title: string;
  labels: string[];
  values: (number | null)[];
  unit?: string;
  maxValue?: number;
  detail?: (i: number) => string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const max = maxValue ?? niceMax(Math.max(0, ...values.map((v) => v ?? 0)));
  const band = plotW / Math.max(1, labels.length);
  const px = (i: number) => PAD.left + band * i + band / 2;
  const py = (v: number) => PAD.top + plotH - (v / max) * plotH;
  const runs: string[] = [];
  let current = "";
  values.forEach((v, i) => {
    if (v === null) {
      if (current) runs.push(current);
      current = "";
    } else current += `${current ? "L" : "M"}${px(i)},${py(v)}`;
  });
  if (current) runs.push(current);
  return (
    <figure className="relative">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={title} className="w-full" onMouseLeave={() => setHover(null)}>
        <Axis max={max} unit={unit} labels={labels} />
        {runs.map((d) => (
          <path key={d} d={d} fill="none" stroke={SERIES.blue} strokeWidth="2" strokeLinejoin="round" />
        ))}
        {hover !== null && <line x1={px(hover)} x2={px(hover)} y1={PAD.top} y2={PAD.top + plotH} stroke="#a3a3a3" strokeWidth="1" />}
        {values.map((v, i) =>
          v === null ? null : (
            <circle key={labels[i]} cx={px(i)} cy={py(v)} r={hover === i ? 5 : 3.5} fill={SERIES.blue} stroke="#ffffff" strokeWidth="2" />
          ),
        )}
        {labels.map((l, i) => (
          <rect key={l} x={PAD.left + band * i} y={PAD.top} width={band} height={plotH} fill="transparent" onMouseEnter={() => setHover(i)} />
        ))}
      </svg>
      {hover !== null && labels[hover] && (
        <Tooltip x={px(hover)}>
          <p className="font-medium text-slate-900">{shortDate(labels[hover])}</p>
          <p className="text-slate-700">{values[hover] === null ? "No data" : `${values[hover]}${unit}`}</p>
          {detail && <p className="text-slate-500">{detail(hover)}</p>}
        </Tooltip>
      )}
      <TableView head={["Period", title]} rows={labels.map((l, i) => [l, values[i] === null ? "—" : `${values[i]}${unit}`])} />
    </figure>
  );
}

/** Ranked horizontal bars with the value written beside each bar. */
export function BarList({ items, empty }: { items: { name: string; count: number }[]; empty: string }) {
  if (items.length === 0) return <p className="text-sm text-slate-500">{empty}</p>;
  const max = Math.max(...items.map((i) => i.count));
  return (
    <ul className="space-y-2">
      {items.map((item) => (
        <li key={item.name} className="text-sm" title={`${item.name}: ${item.count}`}>
          <div className="flex justify-between gap-3 text-slate-700">
            <span className="truncate">{item.name}</span>
            <span className="tabular-nums text-slate-900">{item.count}</span>
          </div>
          <div className="mt-1 h-2 rounded-sm bg-slate-100">
            <div className="h-2 rounded-sm" style={{ width: `${(item.count / max) * 100}%`, background: SERIES.blue }} />
          </div>
        </li>
      ))}
    </ul>
  );
}

/** Used against limit; turns amber at 80% and red at 100% (with the words, not colour alone). */
export function Meter({ label, used, limit, format }: { label: string; used: number; limit: number | null; format: (n: number) => string }) {
  const share = limit ? used / limit : 0;
  const tone = share >= 1 ? "#d03b3b" : share >= 0.8 ? "#c98500" : SERIES.blue;
  return (
    <div>
      <div className="flex justify-between text-sm">
        <span className="font-medium text-slate-800">{label}</span>
        <span className="text-slate-600">
          {format(used)} {limit ? `of ${format(limit)}` : "(unlimited)"}
          {limit ? ` · ${Math.round(share * 100)}%` : ""}
          {share >= 1 ? " · limit reached" : share >= 0.8 ? " · nearly used" : ""}
        </span>
      </div>
      {limit ? (
        <div className="mt-1 h-2 rounded-sm bg-slate-100" role="meter" aria-label={label} aria-valuenow={Math.round(share * 100)} aria-valuemin={0} aria-valuemax={100}>
          <div className="h-2 rounded-sm" style={{ width: `${Math.min(100, share * 100)}%`, background: tone }} />
        </div>
      ) : null}
    </div>
  );
}
