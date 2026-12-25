import client from './client';
import type { ReportMetadata, ReportGenerateRequest, ReportStatus } from '@/types/report';

export const reportApi = {
  list: (params?: { report_type?: string; pool_id?: number; limit?: number }) =>
    client.get<ReportMetadata[]>('/reports', { params }),
  generate: (data: ReportGenerateRequest) =>
    client.post<ReportMetadata>('/reports/generate', data),
  status: (id: number) =>
    client.get<ReportStatus>(`/reports/${id}/status`),
  download: (id:number,signal?:AbortSignal) =>
    client.get<Blob>(`/reports/${id}/download`,{responseType:'blob',signal}),
};
