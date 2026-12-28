import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import LocalPdf from '@/pages/ResearchReports/LocalPdf';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function pick(bytes: string) {
  const file = new File([bytes], 'sample.pdf', { type: 'application/pdf' });
  // jsdom's Blob does not implement text().
  const original = file.slice.bind(file);
  vi.spyOn(file, 'slice').mockImplementation((start, end, type) =>
    Object.assign(original(start, end, type), { text: async () => bytes.slice(start, end) }));
  fireEvent.change(screen.getByLabelText('选择本机 PDF'), { target: { files: [file] } });
}

it('rejects HTML and truncated files before creating a browser URL', async () => {
  const createObjectURL = vi.fn();
  vi.stubGlobal('URL', { createObjectURL });
  render(<LocalPdf />);
  pick('<html>not an original</html>');
  expect(await screen.findByRole('alert')).toHaveTextContent('完整的 PDF');
  pick('%PDF-1.7 without trailer');
  expect(await screen.findByRole('alert')).toHaveTextContent('完整的 PDF');
  expect(createObjectURL).not.toHaveBeenCalled();
});

it('only links a temporary PDF on demand and releases it on removal and unmount', async () => {
  const createObjectURL = vi.fn().mockReturnValueOnce('blob:first').mockReturnValueOnce('blob:second');
  const revokeObjectURL = vi.fn();
  vi.stubGlobal('URL', { createObjectURL, revokeObjectURL });
  const {unmount} = render(<LocalPdf />);
  const pdf = '%PDF-1.5\n%%EOF';
  pick(pdf);
  const link = await screen.findByText('在新标签页打开本机 PDF ↗');
  expect(link).toHaveAttribute('href', 'blob:first');
  expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  expect(createObjectURL.mock.calls[0][0].type).toBe('application/pdf');
  fireEvent.click(screen.getByText('移除'));
  expect(revokeObjectURL).toHaveBeenCalledWith('blob:first');
  pick(pdf);
  await screen.findByText('在新标签页打开本机 PDF ↗');
  unmount();
  expect(revokeObjectURL).toHaveBeenCalledWith('blob:second');
});
