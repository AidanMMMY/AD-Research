import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { ChartWindow, zoomWindow } from '@/components/ChartWindow';
import { profiles } from '@/pages/GlobalIndexDetail/profiles';

afterEach(cleanup);

describe('index identities and time windows', () => {
  it('maps each benchmark explicitly, keeping the two Nasdaq universes separate', () => {
    for (const code of 'nasdaq ndx dow sp500 shcomp szse csi300 hsi n225 kospi twse asx dax ftse cac nifty sensex dxy'.split(' ')) {
      const info = profiles['global_' + code];
      expect(info?.url).toMatch(/^https:\/\//);
      expect(info?.summary).toBeTruthy();
      expect(info?.reading).toBeTruthy();
    }
    expect(profiles.us_vix?.summary).toContain('30 天');
    expect(profiles.global_nasdaq?.name).toBe('Nasdaq Composite');
    expect(profiles.global_ndx?.name).toBe('Nasdaq-100');
    expect(profiles.global_brent).toBeUndefined();
  });
  it('keeps zoom anchored within available observations', () => {
    expect(zoomWindow(0, 100, 100, 2)).toEqual({from:-0.5,to:99.5});
    expect(zoomWindow(10, 40, 100, 0.6)).toEqual({from:16,to:34});
    expect(zoomWindow(0, 1, 2, 0.6)).toEqual({from:-0.5,to:1.5});
  });
  it('submits only complete ordered dates including a single date', () => {
    const onChange = vi.fn();
    render(<ChartWindow onChange={onChange}/>);
    fireEvent.click(screen.getByRole('button', {name:/自定日期/}));
    const form = screen.getByText('应用').closest('form')!;
    fireEvent.submit(form);
    fireEvent.change(screen.getByLabelText('起始交易日期'), {target:{value:'2010-01-04'}});
    fireEvent.change(screen.getByLabelText('结束交易日期'), {target:{value:'2009-12-31'}});
    fireEvent.submit(form);
    expect(onChange).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText('结束交易日期'), {target:{value:'2010-01-04'}});
    fireEvent.submit(form);
    expect(onChange).toHaveBeenCalledWith({from:'2010-01-04',to:'2010-01-04'});
  });
});
