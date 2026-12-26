import {cleanup,render,screen} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import {afterEach,expect,it} from 'vitest';
import {NotebookIssue} from '@/pages/Digest/Notebooks';
afterEach(cleanup);
it('distinguishes reviewed notes, unsupported claims and references',()=>{
  render(<MemoryRouter><NotebookIssue issue={{
    cutoff:'2026-12-27',due:'2027-01-03',models:[],truncated:false,coverage:{},open:[],emerging:[],
    desks:{pets:{name:'宠物',question:'复购？',risk:'低价促销',state:'unknown',items:[]},
      aging:{name:'养老',question:'入住？',risk:'床位闲置',state:'pass',quote:'真实题目',finding:'核实入住率',
        items:[{id:1,source:'source',title:'真实题目',date:'2026-12-23T15:00:00Z'}]}},
  }}/></MemoryRouter>);
  expect(screen.getByText('证据不足')).toBeVisible();
  expect(screen.getByText('核实入住率')).toBeVisible();
  expect(screen.getByText(/真实题目 →/)).toHaveAttribute('href','/news/1');
});
