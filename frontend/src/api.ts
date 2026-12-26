import axios from 'axios'
import { ElMessage } from 'element-plus'

export interface Envelope<T> { code: string; data: T; request_id: string }
export interface Health {
  status: string
  data_version: string
  dependencies: Record<string, { status: 'up' | 'down'; error?: string }>
}

export const api = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || '/api/v1',
  timeout: 10000,
  withCredentials: true,
})

export async function getHealth(): Promise<Envelope<Health>> {
  return (await api.get<Envelope<Health>>('/health/ready')).data
}
api.interceptors.response.use(r=>r, error=>{
  if(error.response?.status===401&&!error.config?.quiet)window.dispatchEvent(new Event('eg-auth-expired'))
  if (!axios.isCancel(error) && !error.config?.quiet) ElMessage.error(error.response?.data?.message || '请求失败，请稍后重试')
  return Promise.reject(error)
})
declare module 'axios' { interface AxiosRequestConfig { quiet?: boolean } }
export interface User { id:string; username:string; email:string|null }
export interface Entity {
  entity_id:string; name:string; type:string; province_name?:string; city_name?:string; province_id?:string;
  honor_tags?:string[]; degree?:string; duration?:string; data_version?:string;
  historical_notice?:string; source_record_id?:string; address?:string; description?:string;
  career_info?:string; rank_info?:Record<string,unknown>; universities?:Entity[]; related?:Entity[];
}
export interface Page<T=Entity> { items:T[]; next_cursor:string|null; coverage?:string|null; total_count?:number|null }
export interface Items<T=Entity> { items:T[]; coverage?:string|null; notice?:string|null }
export interface Regions { regions:Entity[]; honors:string[] }
export interface GraphEdge { source:string; target:string; type:string; provenance:string|null }
export interface Graph { nodes:Entity[]; edges:GraphEdge[]; limited:boolean; max_depth:number }
export interface ScoreCoverage { [key:string]:string|number; university_id:string; province_id:string; year:number; category:string; batch:string; enrollment_type:string }
export interface Score { record_id:string; year:number; category:string; batch:string; enrollment_type:string; score:number|null; rank:number|null; low_score_raw:string; parse_status:string }
export interface History { id:string; query_text:string; route:string; filters:Record<string,string>; created_at:string }
export async function data<T>(path:string,params?:object,signal?:AbortSignal):Promise<T> { return (await api.get<Envelope<T>>(path,{params,signal})).data.data }
