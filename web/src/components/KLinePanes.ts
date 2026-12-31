import type { IChartApi, ISeriesApi, LogicalRange, SeriesType } from 'lightweight-charts';

export type Pane = { chart: IChartApi; series: ISeriesApi<SeriesType> };

// v4 overlay scales leave the main price ruler running through every study.
// Separate plots share actual trading dates, never price units. Only the pane
// receiving the gesture drives the range, so async repaints cannot echo zooms.
export function linkPanes(panes: Pane[]) {
  let owner = panes[0].chart;
  const sync = (source: IChartApi, range: LogicalRange | null) => {
    if (!range || owner !== source) return;
    for (const {chart} of panes) {
      if (chart !== source) chart.timeScale().setVisibleLogicalRange(range);
    }
  };
  const cleanup = panes.map(({chart}) => {
    const plot = chart.chartElement();
    const activate = () => { owner = chart; };
    const onRange = (range: LogicalRange | null) => sync(chart, range);
    plot.addEventListener('pointerdown', activate, true);
    plot.addEventListener('wheel', activate, true);
    chart.timeScale().subscribeVisibleLogicalRangeChange(onRange);
    chart.subscribeCrosshairMove(({logical, time, sourceEvent})=>{
      if (time && !sourceEvent) return;
      for (const peer of panes) {
        if (peer.chart === chart) continue;
        const bar = logical == null ? null : peer.series.dataByIndex(logical);
        const value = bar && ('close' in bar ? bar.close : 'value' in bar ? bar.value : null);
        if (time && typeof value === 'number') peer.chart.setCrosshairPosition(value, time, peer.series);
        else peer.chart.clearCrosshairPosition();
      }
    });
    return () => {
      plot.removeEventListener('pointerdown', activate, true);
      plot.removeEventListener('wheel', activate, true);
      chart.timeScale().unsubscribeVisibleLogicalRangeChange(onRange);
    };
  });
  // Tick widths vary with the market, precision and the visible time range.
  const align = () => {
    const width = Math.max(...panes.map(({chart})=>chart.priceScale('right').width()));
    for (const {chart} of panes) {
      if (chart.priceScale('right').width() < width) {
        chart.priceScale('right').applyOptions({ minimumWidth: width });
      }
    }
  };
  for (const {chart} of panes) chart.timeScale().subscribeSizeChange(align);
  return {
    main() { owner = panes[0].chart; },
    resize(width: number) {
      owner = panes[0].chart;
      for (const {chart} of panes) chart.applyOptions({width});
    },
    remove() {
      for (const clear of cleanup) clear();
      for (const {chart} of panes) chart.timeScale().unsubscribeSizeChange(align);
      for (const {chart} of panes) chart.remove();
    },
  };
}
