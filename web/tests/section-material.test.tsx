import {cleanup,render,screen} from '@testing-library/react';
import {afterEach,expect,it} from 'vitest';
import {SectionMaterials} from '@/pages/Digest/Coverage';
import type {DigestReport} from '@/api/digest';
afterEach(cleanup);

const report:DigestReport = {
  report_date:'2026-12-29', id:1, title:'日报', status:'partial', summary_md:null,
  content_md:null, llm_model:null, finished_at:null,
  sections_json:[
    {title:'要闻',key:'overnight_news',status:'success',chars:1},
    {title:'风险',key:'outlook_risks',status:'success',chars:1},
  ],
  data_snapshot_json:{edition:'m3_daily',snapshot_at:'2026-12-28T22:30:00Z',window_end:'2026-12-28T22:00:00Z',
    package_rows:{news:1,sector:null,sellside:0},coverage_gaps:['sellside']},
};
it('separates package coverage by section and news cutoff from capture time',()=>{
  const {rerender}=render(<SectionMaterials report={report} title="要闻" />);
  expect(screen.getByText(/采集 12-29 06:30 · 资讯截至 12-29 06:00/)).toBeVisible();
  expect(screen.queryByText(/券商研报/)).toBeNull();
  rerender(<SectionMaterials report={report} title="风险" />);
  expect(screen.getByText(/券商研报/)).toHaveTextContent('无样本');
  expect(screen.getByText(/板块/)).toHaveTextContent('覆盖未知');
});
it('keeps historical, mismatched or ambiguous headings unattributed',()=>{
  for(const variant of [{...report,data_snapshot_json:null},
    {...report,sections_json:[...report.sections_json,report.sections_json[0]]},
    {...report,data_snapshot_json:{...report.data_snapshot_json,report_date:'2026-12-30'}}]){
    const {unmount}=render(<SectionMaterials report={variant} title="要闻" />);
    expect(screen.getByText(/未能匹配/)).toBeVisible();
    unmount();
  }
});
