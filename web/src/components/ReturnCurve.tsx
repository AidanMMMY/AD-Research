import { useEffect, useState } from 'react';
import ReactECharts from 'echarts-for-react/lib/core';
import echarts from '@/utils/echarts';
import type { EChartsOption } from 'echarts';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { resolveChartColor, resolveChartColors, subscribeChartThemeCache } from '@/utils/chartColors';

interface SeriesData {
  name: string;
  values: (number | null)[];
}

interface ReturnCurveProps {
  dates: string[];
  series: SeriesData[];
  reducedMotion?: boolean;
}

function chartColors() {
  return {
    palette: resolveChartColors(
      Array.from({ length: 10 }, (_, i) => `--chart-series-${i + 1}`),
      [
        '#0072B2', '#E69F00', '#009E73', '#CC79A7', '#56B4E9',
        '#F0E442', '#D55E00', '#000000', '#4f46e5', '#65a30d',
      ],
    ),
    bgElevated: resolveChartColor('--bg-elevated'),
    borderDefault: resolveChartColor('--border-default'),
    textPrimary: resolveChartColor('--text-primary'),
    textSecondary: resolveChartColor('--text-secondary'),
    textTertiary: resolveChartColor('--text-tertiary'),
  };
}

export default function ReturnCurve({ series, dates: allDates, reducedMotion }: ReturnCurveProps) {
  const isMobile = useIsMobile();
  const [colors, setColors] = useState(chartColors);
  useEffect(() => subscribeChartThemeCache(() => setColors(chartColors())), []);
  const { palette, bgElevated, borderDefault, textPrimary, textSecondary, textTertiary } = colors;
  const [showData, setShowData] = useState(false);
  const labelInterval = Math.max(0, Math.floor(allDates.length / (isMobile ? 3 : 8)));

  const option: EChartsOption = {
    animation: !reducedMotion,
    backgroundColor: 'transparent',
    textStyle: { fontFamily: '--font-sans' },
    tooltip: {
      trigger: 'axis',
      confine: true,
      valueFormatter: value => typeof value === 'number' && Number.isFinite(value) ? `${value.toFixed(2)}%` : '无报价',
      backgroundColor: bgElevated,
      borderColor: borderDefault,
      textStyle: { color: textPrimary },
    },
    legend: {
      type: 'scroll',
      top: 0,
      textStyle: { color: textSecondary, fontSize: 12 },
      pageTextStyle: { color: textSecondary },
    },
    grid: { left: isMobile ? 45 : 50, right: 20, top: 40, bottom: 30, borderColor: borderDefault },
    xAxis: {
      type: 'category',
      data: allDates,
      axisLabel: {
        fontSize: 12,
        color: textSecondary,
        interval: labelInterval,
      },
      axisLine: { lineStyle: { color: textTertiary } },
      axisTick: { lineStyle: { color: textTertiary } },
      splitLine: { show: false },
    },
    yAxis: {
      type: 'value',
      axisLabel: { formatter: '{value}%', fontSize: 12, color: textSecondary },
      axisLine: { lineStyle: { color: textTertiary } },
      axisTick: { lineStyle: { color: textTertiary } },
      splitLine: { show: true, lineStyle: { color: borderDefault, type: 'dashed', opacity: 0.5 } },
    },
    series: series.map((s, idx) => ({
      name: s.name,
      type: 'line',
      data: s.values,
      connectNulls: false,
      symbol: 'circle',
      symbolSize: 5,
      showSymbol: allDates.length <= 60 || s.values.includes(null),
      lineStyle: {
        width: 2,
      },
      itemStyle: {
        color: palette[idx % palette.length],
      },
    })),
  };

  return (
    <>
      <ReactECharts echarts={echarts} option={option} notMerge style={{ height: isMobile ? 240 : 320 }} role="img" aria-label="收益曲线图" />
      <details onToggle={event => setShowData(event.currentTarget.open)}>
        <summary>查看收益数据表</summary>
        {showData && (
          <div className="ad-table-scroll" style={{ maxHeight: 320, overflow: 'auto' }}>
            <table aria-label="按交易日对齐的收益率">
              <thead>
                <tr><th scope="col">交易日</th>{series.map(line => <th scope="col" key={line.name}>{line.name}</th>)}</tr>
              </thead>
              <tbody>
                {allDates.map((date, i) => (
                  <tr key={date}>
                    <th scope="row">{date}</th>
                    {series.map(line => (
                      <td key={line.name}>{line.values[i] == null ? '无报价' : `${line.values[i].toFixed(2)}%`}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </details>
    </>
  );
}
