import { useLayoutEffect, useMemo, useRef } from 'react';
import type { EChartsInstance } from 'echarts-for-react/lib/types';
import ReactECharts from 'echarts-for-react/lib/core';
import { CandlestickChart } from 'echarts/charts';
import { useChartPalette } from '@/hooks/useChartPalette';
import { resolveChartColor } from '@/utils/chartColors';
import echarts from '@/utils/echarts';
import { price, type Observations } from './series';

echarts.use([CandlestickChart]);

function scale(n: number) {
  return n >= 10000 ? price(Math.round(n / 100) / 100) + '万' : price(n);
}

export default function HistoryChart({ points, onPick }: {
  points: Observations;
  onPick: (date: string) => void;
}) {
  const palette = useChartPalette();
  const option = useMemo(() => {
    const rise = resolveChartColor('--color-rise');
    const fall = resolveChartColor('--color-fall');
    const [settle, volume, interest] = palette.series;
    const grids = [0, 1, 2];
    const dates = points.map(p => p.bar.trade_date);
    const label = { color: palette.label, hideOverlap: true };
    const axis = { axisTick: { show: false }, axisLine: { show: false } };
    // Do not bridge long unobserved intervals with a settlement or interest line.
    const segments = (value: (p: Observations[number]) => number | null) =>
      points.flatMap(p => p.gap ? [[p.bar.trade_date, null], [p.bar.trade_date, value(p)]] : [[p.bar.trade_date, value(p)]]);
    return {
      animation: false,
      grid: grids.map(i => ({ top: [8, 254, 337][i], height: [230, 67, 67][i], left: 64, right: 16 })),
      axisPointer: { link: [{xAxisIndex: 'all'}], label: { show: false } },
      xAxis: grids.map(i => ({
        ...axis, type: 'category', gridIndex: i, data: dates,
        axisLabel: { ...label, show: i === 2, margin: 10 },
      })),
      yAxis: grids.map(i => ({
        ...axis, type: 'value', gridIndex: i, scale: i === 0, splitNumber: i ? 2 : 5,
        axisLabel: { ...label, formatter: i ? scale : price }, splitLine: palette.splitLine,
      })),
      dataZoom: [
        { type: 'slider', xAxisIndex: grids, bottom: 6, height: 22, left: 64, right: 16,
          showDataShadow: false, textStyle: { color: palette.label }, borderColor: palette.tooltip.borderColor },
        { type: 'inside', xAxisIndex: grids, zoomOnMouseWheel: 'ctrl', moveOnMouseMove: false },
      ],
      tooltip: {
        ...palette.tooltip, trigger: 'axis', confine: true, renderMode: 'richText',
        formatter: (events: { axisValue: string }[]) => {
          const p = points[dates.indexOf(events[0]?.axisValue)];
          if (!p) return '';
          const b = p.bar;
          return [b.trade_date + (b.rollover ? ' · 换月' : ''),
            '开 / 收   ' + price(b.open) + ' / ' + price(b.close),
            '高 / 低   ' + price(b.high) + ' / ' + price(b.low),
            '结算   ' + price(b.settle), '成交   ' + price(b.volume) + ' 手',
            '持仓   ' + price(b.open_interest) + ' 手'].join('\n');
        },
      },
      series: [
        { type: 'candlestick', name: '日 K', large: false,
          data: points.map(p => p.ohlc ?? ['-', '-', '-', '-']),
          itemStyle: { color: rise, color0: fall, borderColor: rise, borderColor0: fall },
          markLine: { silent: true, symbol: 'none', label: { show: false },
            lineStyle: { color: palette.label, type: 'dashed', opacity: 0.6 },
            data: points.filter(p => p.bar.rollover).map(p => ({ xAxis: p.bar.trade_date })) } },
        { type: 'line', name: '结算', color: settle, showSymbol: points.length === 1,
          lineStyle: { width: 1.4 }, data: segments(p => p.settle) },
        { type: 'bar', name: '成交量', xAxisIndex: 1, yAxisIndex: 1, color: volume,
          data: points.map(p => p.bar.volume) },
        { type: 'line', name: '持仓量', xAxisIndex: 2, yAxisIndex: 2, color: interest,
          showSymbol: points.length === 1, data: segments(p => p.bar.open_interest) },
      ],
    };
  }, [palette, points]);

  // Candles can be narrower than one pixel. Resolve the trading day from
  // the axis even when a tap misses the candle or the day has no valid OHLC.
  const current = useRef({ points, onPick });
  useLayoutEffect(() => { current.current = { points, onPick }; }, [points, onPick]);
  function bindSelection(chart: EChartsInstance) {
    chart.getZr().on('click', e => {
      const point = [e.offsetX, e.offsetY];
      const gridIndex = [0, 1, 2].find(i => chart.containPixel({ gridIndex: i }, point));
      if (gridIndex == null) return;
      const [index] = chart.convertFromPixel({ gridIndex }, point);
      const row = current.current.points[Math.round(index)];
      if (row) current.current.onPick(row.bar.trade_date);
    });
  }

  return <ReactECharts role="img" aria-label="日 K 线、结算价、成交量和持仓量，逐日数据见下表"
    echarts={echarts} option={option} notMerge onChartReady={bindSelection} style={{ height: 466 }} />;
}
