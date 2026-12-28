import { afterEach, expect, it } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { useAIChatSheetStore as store } from '@/pages/AIChat/aiChatSheetStore';
import ReviewDraft from '@/components/ReviewDraft';

function Test() {
  const location=useLocation();
  return <><output>{location.pathname+location.search}</output>
    <ReviewDraft label="核对" question="找出分歧" evidence={['材料一','材料二']} /></>;
}
afterEach(()=>{cleanup();store.setState(store.getInitialState(),true);});
it('opens an unsent, isolated draft without putting evidence into the URL',()=>{
  store.setState({activeSession:123});
  render(<MemoryRouter><Test/></MemoryRouter>);
  fireEvent.click(screen.getByText(/预览问题/));
  expect(store.getState().draft).toBe('');
  fireEvent.click(screen.getByText('带入 AI 助手'));
  expect(store.getState().activeSession).toBeNull();
  expect(store.getState().draft).toContain('材料二');
  expect(screen.getByText('/chat?review=1')).toBeTruthy();
});
it('preserves an existing draft',()=>{
  store.setState({draft:'保留'});
  render(<MemoryRouter><Test/></MemoryRouter>);
  fireEvent.click(screen.getByText('带入 AI 助手'));
  expect(screen.getByText(/已保留/)).toBeTruthy();
  expect(store.getState().draft).toBe('保留');
});
