import {cleanup,render,screen} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import {afterEach,expect,it} from 'vitest';
import {NotebookIssue} from '@/pages/Digest/Notebooks';
afterEach(cleanup);
it('distinguishes reviewed notes, unsupported claims and references',()=>{
  const item={id:1,source:'source',title:'真实题目',date:'2026-12-23T15:00:00Z'};
  render(<MemoryRouter><NotebookIssue issue={{
    cutoff:'2026-12-27',due:'2027-01-03',models:[],truncated:false,coverage:{},open:[item],emerging:[{term:'观察',items:[item],sources:2,recurring:false}],
    desks:{pets:{name:'宠物',question:'复购？',risk:'低价促销',state:'unknown',items:[],reason:'标题未披露续保率'},
      aging:{name:'养老',question:'入住？',risk:'床位闲置',state:'pass',quote:'真实题目',finding:'核实入住率',
        items:[item]}},
  }}/></MemoryRouter>);
  expect(screen.getByText('证据不足')).toBeVisible();
  expect(screen.getByText(/标题未披露续保率/)).toBeVisible();
  expect(screen.queryByText(/另有 0 条/)).not.toBeInTheDocument();
  expect(screen.getByText('核实入住率')).toBeVisible();
  const links=screen.getAllByText(/真实题目 →/);
  for (const link of links) expect(link).toHaveAttribute('href','/news/1');
  expect(links.map(link=>link.dataset.radarLink)).toEqual(['desk-aging-1','cluster-0-1','open-1']);
});

it('keeps review progress separate from evidence-backed findings and hides unverified text',()=>{
  render(<MemoryRouter><NotebookIssue issue={{
    cutoff:'2026-12-27',due:'2027-01-03',models:[],truncated:false,coverage:{},open:[],emerging:[],
    review:{status:'pending',stage:'evidence',reason:'response',completed:1,total:2},
    inspection:{state:'not_started',sample:0,issuers:5,items:[]},
    desks:{
      pets:{name:'宠物',question:'复购？',risk:'低价促销',state:'pending',items:[],finding:'未核实的判断'},
      aging:{name:'养老',question:'入住？',risk:'床位闲置',state:'pass',items:[],quote:'原题不存在',finding:'缺失依据的判断'},
    },
  }}/></MemoryRouter>);
  expect(screen.getByText(/已核对 1 \/ 2 个送审领域/)).toHaveTextContent('提取证据阶段');
  expect(screen.getByText(/未取得可用的结构化结果/)).toBeVisible();
  expect(screen.queryByText(/未核实的判断|缺失依据的判断|两轮通过|选取 0 条/)).not.toBeInTheDocument();
  expect(screen.getByText(/跨行业核对尚未启动/)).toBeVisible();
  expect(screen.getByText('未定位到原题')).toBeVisible();
});

it('offers an anchored question, comparing only prior dated findings with reviewed material',()=>{
  const item={id:1,source:'source',title:'真实题目',date:'2026-12-23T15:00:00Z'};
  const desk={name:'养老',question:'入住率有何变化？',risk:'空置',state:'pass',items:[item],quote:item.title,finding:'本期表述'};
  render(<MemoryRouter><NotebookIssue issue={{
    cutoff:'2026-12-27',due:'2027-01-03',models:[],truncated:false,coverage:{},open:[],emerging:[],
    desks:{
      aging:{...desk,previous:{cutoff:'2026-12-20',finding:'前期表述'}},
      pets:{...desk,name:'宠物',state:'conflict',question:'是否复购？',previous:{cutoff:'2027-01-03',finding:'未来判断'}},
    },
  }}/></MemoryRouter>);
  expect(screen.getByRole('link',{name:/待核.*宠物/})).toHaveAttribute('href','#desk-pets');
  expect(screen.getByText('前期表述')).toBeVisible();
  expect(screen.queryByText('未来判断')).toBeNull();
});
