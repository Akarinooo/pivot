import { useEffect, useRef } from "react";
import { AreaSeries, ColorType, createChart, LineSeries, type IChartApi } from "lightweight-charts";

type Point = { t: string; v: number };
const EMPTY_OVERLAYS: { name: string; data: Point[] }[] = [];

function dedupSort(pts: Point[]) {
  const byTime = new Map<string, number>();
  for (const p of pts) {
    if (p.t && Number.isFinite(p.v)) byTime.set(p.t, p.v);
  }
  return [...byTime.entries()].sort((a, b) => a[0].localeCompare(b[0])).map(([time, value]) => ({ time, value }));
}

/** Price (area, accent) with optional SMA overlays in muted ink. One axis only. */
export function PriceChart({ main, overlays = EMPTY_OVERLAYS, up = true, height = 300 }: {
  main: Point[]; overlays?: { name: string; data: Point[] }[]; up?: boolean; height?: number;
}) {
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);

  useEffect(() => {
    if (!el.current) return;
    const mainData = dedupSort(main);
    if (!mainData.length) return;
    const color = up ? "#3ecf8e" : "#f0616d";
    const c = createChart(el.current, {
      height,
      layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: "#6b7470", fontFamily: "Geist Mono Variable" },
      grid: { vertLines: { visible: false }, horzLines: { color: "rgba(255,255,255,0.04)" } },
      rightPriceScale: { borderVisible: false },
      timeScale: { borderVisible: false },
      crosshair: { vertLine: { color: "rgba(255,255,255,0.2)", labelBackgroundColor: "#171b19" }, horzLine: { color: "rgba(255,255,255,0.2)", labelBackgroundColor: "#171b19" } },
      handleScroll: false, handleScale: false,
    });
    chart.current = c;
    const area = c.addSeries(AreaSeries, {
      lineColor: color, lineWidth: 2, topColor: up ? "rgba(62,207,142,0.22)" : "rgba(240,97,109,0.22)", bottomColor: "rgba(0,0,0,0)",
      priceLineVisible: false,
    });
    area.setData(mainData);
    const shades = ["rgba(232,236,234,0.55)", "rgba(232,236,234,0.28)"];
    overlays.forEach((o, i) => {
      const od = dedupSort(o.data);
      if (!od.length) return;
      const s = c.addSeries(LineSeries, { color: shades[i % 2], lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, title: o.name });
      s.setData(od);
    });
    c.timeScale().fitContent();
    const ro = new ResizeObserver(() => el.current && c.applyOptions({ width: el.current.clientWidth }));
    ro.observe(el.current);
    return () => { ro.disconnect(); c.remove(); };
  }, [main, overlays, up, height]);

  return <div ref={el} className="w-full" style={{ height }} />;
}
