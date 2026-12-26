import { zoomWindow } from './ChartWindow';
import { adjustOHLC, validBars } from '@/utils/priceBars';
import { Component, useEffect, useRef, useState } from 'react';
import { createChart, IChartApi, ISeriesApi, CandlestickData, HistogramData, LineData, Time, ColorType, LineStyle } from 'lightweight-charts';
import type { OHLCV } from '@/types/instrument';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { resolveChartColor, subscribeChartThemeCache } from '@/utils/chartColors';
import { chartA11yProps } from '@/utils/a11y';

interface IndicatorOverlay {
  ma5?: boolean;
  ma10?: boolean;
  ma20?: boolean;
  ma60?: boolean;
  bb?: boolean;
  rsi?: boolean;
  macd?: boolean;
}

interface KLineChartProps {
  data: OHLCV[];
  overlays?: IndicatorOverlay;
  adjusted?: boolean;
  precision?: number;
}

function calcSMA(data: { close: number }[], period: number): (number | null)[] {
  const result: (number | null)[] = [];
  for (let i = 0; i < data.length; i++) {
    if (i < period - 1) {
      result.push(null);
    } else {
      let sum = 0;
      for (let j = 0; j < period; j++) {
        sum += data[i - j].close;
      }
      result.push(sum / period);
    }
  }
  return result;
}

function calcBB(data: { close: number }[], period: number = 20, stdDev: number = 2) {
  const upper: (number | null)[] = [];
  const lower: (number | null)[] = [];
  const sma = calcSMA(data, period);
  for (let i = 0; i < data.length; i++) {
    if (i < period - 1 || sma[i] === null) {
      upper.push(null);
      lower.push(null);
    } else {
      let sumSq = 0;
      for (let j = 0; j < period; j++) {
        const diff = data[i - j].close - (sma[i] as number);
        sumSq += diff * diff;
      }
      const std = Math.sqrt(sumSq / (period - 1));
      upper.push((sma[i] as number) + stdDev * std);
      lower.push((sma[i] as number) - stdDev * std);
    }
  }
  return { upper, lower, sma };
}

function calcRSI(data: { close: number }[], period: number = 14): (number | null)[] {
  const result: (number | null)[] = [];
  if (data.length <= period) {
    return data.map(() => null);
  }
  let gains = 0;
  let losses = 0;
  for (let i = 1; i <= period; i++) {
    const change = data[i].close - data[i - 1].close;
    if (change > 0) gains += change;
    else losses -= change;
  }
  let avgGain = gains / period;
  let avgLoss = losses / period;
  for (let i = 0; i < data.length; i++) {
    if (i < period) {
      result.push(null);
    } else {
      if (i > period) {
        const change = data[i].close - data[i - 1].close;
        const gain = change > 0 ? change : 0;
        const loss = change < 0 ? -change : 0;
        avgGain = (avgGain * (period - 1) + gain) / period;
        avgLoss = (avgLoss * (period - 1) + loss) / period;
      }
      if (avgLoss === 0) {
        result.push(100);
      } else {
        const rs = avgGain / avgLoss;
        result.push(100 - 100 / (1 + rs));
      }
    }
  }
  return result;
}

function calcMACD(data: { close: number }[], fast: number = 12, slow: number = 26, signal: number = 9) {
  const ema = (arr: number[], period: number): number[] => {
    const k = 2 / (period + 1);
    const result: number[] = [arr[0]];
    for (let i = 1; i < arr.length; i++) {
      result.push(arr[i] * k + result[i - 1] * (1 - k));
    }
    return result;
  };
  const closes = data.map((d) => d.close);
  const emaFast = ema(closes, fast);
  const emaSlow = ema(closes, slow);
  const dif = emaFast.map((v, i) => v - emaSlow[i]);
  const dea = ema(dif, signal);
  const hist = dif.map((v, i) => v - dea[i]);
  return { dif, dea, hist };
}

export const DEFAULT_OVERLAYS: IndicatorOverlay = {
  ma5: true,
  ma10: false,
  ma20: true,
  ma60: false,
  bb: false,
  rsi: true,
  macd: false,
};

// Keep an invalid series or an unsupported canvas local to the chart.
export default class KLineChart extends Component<KLineChartProps, {failed:boolean}> {
  state = {failed:false};
  static getDerivedStateFromError() { return {failed:true}; }
  render() {
    if (this.state.failed) return <div className="kline-chart__error" role="alert">
      暂时无法显示图表。<button onClick={() => this.setState({failed:false})}>重新加载</button>
    </div>;
    return <ChartCanvas {...this.props} />;
  }
}

function ChartCanvas({ data, overlays = DEFAULT_OVERLAYS, adjusted = false, precision = 2 }: KLineChartProps) {
  const chartContainerRef = useRef<HTMLDivElement>(null);
  const dates = useRef<string[]>([]);
  const [extent, setExtent] = useState('');
  function zoom(factor: number) {
    const scale = chartRef.current?.timeScale();
    const range = scale?.getVisibleLogicalRange();
    if (scale && range && dates.current.length > 1) {
      scale.setVisibleLogicalRange(zoomWindow(range.from, range.to, dates.current.length, factor));
    }
  }
  const chartRef = useRef<IChartApi | null>(null);
  const candlestickRef = useRef<ISeriesApi<'Candlestick'> | null>(null);
  const volumeRef = useRef<ISeriesApi<'Histogram'> | null>(null);
  const ma5Ref = useRef<ISeriesApi<'Line'> | null>(null);
  const ma10Ref = useRef<ISeriesApi<'Line'> | null>(null);
  const ma20Ref = useRef<ISeriesApi<'Line'> | null>(null);
  const ma60Ref = useRef<ISeriesApi<'Line'> | null>(null);
  const bbUpperRef = useRef<ISeriesApi<'Line'> | null>(null);
  const bbLowerRef = useRef<ISeriesApi<'Line'> | null>(null);
  const rsiRef = useRef<ISeriesApi<'Line'> | null>(null);
  const macdHistRef = useRef<ISeriesApi<'Histogram'> | null>(null);
  const macdDifRef = useRef<ISeriesApi<'Line'> | null>(null);
  const macdDeaRef = useRef<ISeriesApi<'Line'> | null>(null);

  const isMobile = useIsMobile();
  const containerHeight = isMobile ? 350 : 500;
  const [themeTick, setThemeTick] = useState(0);
  useEffect(() => subscribeChartThemeCache(() => setThemeTick(t => t + 1)), []);

  useEffect(() => {
    const container = chartContainerRef.current;
    if (!container) return;
    const resolvedUpColor = resolveChartColor('--color-rise');
    const resolvedDownColor = resolveChartColor('--color-fall');
    // 统一解析器（chartColors.ts）；显式 fallback 为浅色默认值，
    // 仅在 SSR / no-DOM 时生效，浏览器内总是读到当前主题计算值。
    const c = {
      bgBase: resolveChartColor('--bg-base', '#FAFBFC'),
      textSecondary: resolveChartColor('--text-secondary', '#5B6778'),
      textTertiary: resolveChartColor('--text-tertiary', '#8894A4'),
      borderDefault: resolveChartColor('--border-default', '#e5e7eb'),
      accent: resolveChartColor('--accent', '#2563EB'),
      mid: resolveChartColor('--chart-series-3'),
      long: resolveChartColor('--chart-series-4'),
      short: resolveChartColor('--chart-series-7'),
    };

    const chart = createChart(container, {
      layout: {
        background: { type: ColorType.Solid, color: c.bgBase },
        textColor: c.textSecondary,
      },
      grid: {
        vertLines: { color: c.borderDefault },
        horzLines: { color: c.borderDefault },
      },
      crosshair: { mode: 1 as any },
      rightPriceScale: { borderColor: c.borderDefault },
      timeScale: { borderColor: c.borderDefault, minBarSpacing: 0.01, lockVisibleTimeRangeOnResize: true },
      height: containerHeight,
    });

    chartRef.current = chart;
    const scale = chart.timeScale();
    const updateExtent = () => {
      const viewport = scale.getVisibleLogicalRange();
      const days = dates.current;
      if (!viewport || !days.length) return;
      const first = Math.max(0, Math.floor(viewport.from + 0.0001));
      const last = Math.min(days.length - 1, Math.ceil(viewport.to - 0.0001));
      setExtent(first > last ? '视窗外' : days[first] + ' 至 ' + days[last] + ' · ' + (last - first + 1) + ' 期');
    };
    scale.subscribeVisibleLogicalRangeChange(updateExtent);

    const candlestick = chart.addCandlestickSeries({
      priceFormat: { type:'price', precision, minMove: 10 ** -precision },
      upColor: resolvedUpColor,
      downColor: resolvedDownColor,
      borderUpColor: resolvedUpColor,
      borderDownColor: resolvedDownColor,
      wickUpColor: resolvedUpColor,
      wickDownColor: resolvedDownColor,
    });
    candlestickRef.current = candlestick;

    const volume = chart.addHistogramSeries({
      color: c.mid,
      priceFormat: { type: 'volume' },
      priceScaleId: 'volume',
      priceLineVisible: false, lastValueVisible: false,
    });
    volumeRef.current = volume;

    const maOptions = { lastValueVisible: false, priceLineVisible: false, priceScaleId: 'right' };
    ma5Ref.current = chart.addLineSeries({ color: c.accent, lineWidth: 1, ...maOptions });
    ma10Ref.current = chart.addLineSeries({ color: c.short, lineWidth: 1, ...maOptions });
    ma20Ref.current = chart.addLineSeries({ color: c.mid, lineWidth: 1, ...maOptions });
    ma60Ref.current = chart.addLineSeries({ color: c.long, lineWidth: 1, ...maOptions });

    bbUpperRef.current = chart.addLineSeries({ color: c.accent, lineWidth: 1, lineStyle: LineStyle.Dashed, ...maOptions });
    bbLowerRef.current = chart.addLineSeries({ color: c.accent, lineWidth: 1, lineStyle: LineStyle.Dashed, ...maOptions });

    rsiRef.current = chart.addLineSeries({
      color: c.long,
      lineWidth: 1,
      lastValueVisible: false,
      priceLineVisible: false,
      priceScaleId: 'rsi',
    });

    macdHistRef.current = chart.addHistogramSeries({
      priceScaleId: 'macd',
      lastValueVisible: false,
      priceLineVisible: false,
    });
    macdDifRef.current = chart.addLineSeries({ color: c.textTertiary, lineWidth: 1, priceScaleId: 'macd', lastValueVisible: false, priceLineVisible: false });
    macdDeaRef.current = chart.addLineSeries({ color: c.accent, lineWidth: 1, priceScaleId: 'macd', lastValueVisible: false, priceLineVisible: false });

    const handleResize = () => {
      if (chartContainerRef.current) {
        chart.applyOptions({ width: chartContainerRef.current.clientWidth, height: chartContainerRef.current.clientHeight || containerHeight });
      }
    };

    // Use ResizeObserver for container-driven resize (works for drawer open/close, orientation change etc.)
    const ro = new ResizeObserver(handleResize);
    ro.observe(container);

    const handleDoubleClick = () => {
      chart.timeScale().fitContent();
    };
    container.addEventListener('dblclick', handleDoubleClick);

    return () => {
      ro.disconnect();
      container.removeEventListener('dblclick', handleDoubleClick);
      scale.unsubscribeVisibleLogicalRangeChange(updateExtent);
      chartRef.current = null;
      dates.current = [];
      chart.remove();
    };
  }, [containerHeight, precision, themeTick]);

  // Refill the series on a theme or breakpoint change, even with the same data.
  useEffect(() => {
    if (!candlestickRef.current || !volumeRef.current) return;
    const resolvedUpColor = resolveChartColor('--color-rise');
    const resolvedDownColor = resolveChartColor('--color-fall');
    const validData = validBars(data);
    const previous = dates.current;
    dates.current = validData.map(item => item.trade_date);
    const preserve = previous.length === validData.length && previous.every((day,i) => day === dates.current[i]);
    const range = preserve && chartRef.current?.timeScale().getVisibleLogicalRange();
    // An empty update must clear the prior candle and indicator series.
    if (!validData.length) {
      for (const series of [candlestickRef, volumeRef, ma5Ref, ma10Ref, ma20Ref, ma60Ref,
        bbUpperRef, bbLowerRef, rsiRef, macdHistRef, macdDifRef, macdDeaRef]) {
        series.current?.setData([]);
      }
      return;
    }

    // Independent overlay scales share a canvas. Reserve a band for each lower study.
    const macdBand = overlays.macd ? 0.16 : 0;
    const rsiBand = overlays.rsi ? 0.15 : 0;
    const studies = macdBand + rsiBand;
    candlestickRef.current.priceScale().applyOptions({scaleMargins:{top:0.06, bottom:0.18+studies}});
    volumeRef.current.priceScale().applyOptions({scaleMargins:{top:0.86-studies, bottom:0.015+studies}});
    if (rsiBand) rsiRef.current?.priceScale().applyOptions({scaleMargins:{top:1-studies, bottom:macdBand+0.025}});
    if (macdBand) macdHistRef.current?.priceScale().applyOptions({scaleMargins:{top:1-macdBand, bottom:0.02}});
    const adjustedData = adjusted ? adjustOHLC(validData) : validData;

    const toTime = (d: { trade_date: string }) => d.trade_date as Time;
    const times = adjustedData.map(toTime);

    const candleData: CandlestickData[] = adjustedData.map((d) => ({
      time: toTime(d),
      open: d.open,
      high: d.high,
      low: d.low,
      close: d.close,
    }));

    const volumeData: HistogramData[] = adjustedData.filter(d => Number.isFinite(d.volume)).map((d) => ({
      time: toTime(d),
      value: d.volume!,
      color: d.close >= d.open ? resolvedUpColor : resolvedDownColor,
    }));

    candlestickRef.current.setData(candleData);
    volumeRef.current.setData(volumeData);

    const ma5Data = calcSMA(adjustedData, 5);
    const ma10Data = calcSMA(adjustedData, 10);
    const ma20Data = calcSMA(adjustedData, 20);
    const ma60Data = calcSMA(adjustedData, 60);

    const toLineData = (values: (number | null)[]): LineData[] =>
      values
        .map((v, i) => (v !== null ? { time: times[i], value: v } : null))
        .filter((d): d is LineData => d !== null);

    if (overlays.ma5) ma5Ref.current?.setData(toLineData(ma5Data));
    else ma5Ref.current?.setData([]);

    if (overlays.ma10) ma10Ref.current?.setData(toLineData(ma10Data));
    else ma10Ref.current?.setData([]);

    if (overlays.ma20) ma20Ref.current?.setData(toLineData(ma20Data));
    else ma20Ref.current?.setData([]);

    if (overlays.ma60) ma60Ref.current?.setData(toLineData(ma60Data));
    else ma60Ref.current?.setData([]);

    if (overlays.bb) {
      const bb = calcBB(adjustedData, 20, 2);
      bbUpperRef.current?.setData(toLineData(bb.upper));
      bbLowerRef.current?.setData(toLineData(bb.lower));
    } else {
      bbUpperRef.current?.setData([]);
      bbLowerRef.current?.setData([]);
    }

    if (overlays.rsi) {
      const rsiData = calcRSI(adjustedData, 14);
      rsiRef.current?.setData(toLineData(rsiData));
      chartRef.current?.priceScale('rsi').applyOptions({ visible: true });
    } else {
      rsiRef.current?.setData([]);
      chartRef.current?.priceScale('rsi').applyOptions({ visible: false });
    }

    if (overlays.macd) {
      const macd = calcMACD(adjustedData, 12, 26, 9);
      const histData: HistogramData[] = macd.hist.map((v, i) => ({
        time: times[i],
        value: v,
        color: v >= 0 ? resolvedUpColor : resolvedDownColor,
      }));
      macdHistRef.current?.setData(histData);
      macdDifRef.current?.setData(toLineData(macd.dif));
      macdDeaRef.current?.setData(toLineData(macd.dea));
      chartRef.current?.priceScale('macd').applyOptions({ visible: true });
    } else {
      macdHistRef.current?.setData([]);
      macdDifRef.current?.setData([]);
      macdDeaRef.current?.setData([]);
      chartRef.current?.priceScale('macd').applyOptions({ visible: false });
    }

    const scale = chartRef.current?.timeScale();
    if (range) scale?.setVisibleLogicalRange(range);
    else scale?.fitContent();
  }, [data, overlays, adjusted, containerHeight, precision, themeTick]);

  return <>
    {data.length > 0 && <div className="chart-lens" role="group" aria-label="K线视窗">
      <span>可见 {extent}</span>
      <button type="button" aria-label="缩小时间轴" onClick={() => zoom(1.6)}>−</button>
      <button type="button" aria-label="放大时间轴" onClick={() => zoom(0.6)}>＋</button>
      <button type="button" onClick={() => chartRef.current?.timeScale().fitContent()}>适合窗口</button>
      <small>{isMobile ? '双指缩放 · 拖动平移' : '滚轮缩放 · 拖动平移'}</small>
    </div>}
    <div ref={chartContainerRef} className="kline-chart" style={{ height: containerHeight }} {...chartA11yProps('K 线图')} />
  </>;
}
