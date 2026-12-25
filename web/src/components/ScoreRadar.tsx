import { useChartPalette } from '@/hooks/useChartPalette';
import ReactECharts from 'echarts-for-react/lib/core';
import echarts from '@/utils/echarts';
import type { EChartsOption } from 'echarts';
import { useIsMobile } from '@/hooks/useBreakpoint';

interface ScoreRadarProps {
  data: {
    score_return: number;
    score_risk: number;
    score_sharpe: number;
    score_liquidity: number;
    score_trend: number;
  };
}

export default function ScoreRadar({ data }: ScoreRadarProps) {
  const isMobile = useIsMobile();
  const palette = useChartPalette();
  const accent = palette.series[0];
  const borderDefault = palette.tooltip.borderColor;
  const option: EChartsOption = {
    backgroundColor: 'transparent',
    textStyle: palette.textStyle,
    radar: {
      indicator: [
        { name: '收益能力', max: 100 },
        { name: '风险控制', max: 100 },
        { name: '夏普比率', max: 100 },
        { name: '流动性', max: 100 },
        { name: '趋势强度', max: 100 },
      ],
      radius: isMobile ? '55%' : '65%',
      axisName: {
        color: palette.label,
        fontSize: 12,
      },
      splitArea: {
        areaStyle: {
          color: ['transparent', palette.tooltip.backgroundColor],
        },
      },
      splitLine: {
        lineStyle: {
          color: borderDefault,
        },
      },
      axisLine: {
        lineStyle: {
          color: borderDefault,
        },
      },
    },
    series: [{
      type: 'radar',
      data: [{
        value: [
          data.score_return,
          data.score_risk,
          data.score_sharpe,
          data.score_liquidity,
          data.score_trend,
        ],
        name: '评分',
        areaStyle: { opacity: 0.3, color: accent },
        lineStyle: { color: accent, width: 2 },
        itemStyle: { color: accent },
      }],
    }],
    tooltip: {
      trigger: 'item',
      ...palette.tooltip,
    },
  };

  return <ReactECharts echarts={echarts} option={option} style={{ height: isMobile ? 240 : 300 }} role="img" aria-label="评分雷达图" />;
}