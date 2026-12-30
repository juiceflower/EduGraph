import axios from 'axios'
import type { Entity } from './api'

/** 保持与后端RagAnswer一致，前端只显示服务返回的答案和来源，不生成模拟回答。 */
export interface Evidence {
  evidence_id:string; entity_id:string; entity_type:string; title:string; text:string
  source_record_id:string; field_path:string; data_version:string; source_url:string|null; source_kind:string
  source_records?:Array<{role:string; record_id:string; source_record_id:string|null}>
  source_scope?:'shared'|'school_attributed'|'catalog_entry'|null
  document_id?:string|null; source_start?:number|null; source_end?:number|null
}
export interface SubgraphNode {
  id:string; name:string; type:string; role:string; score?:number
}
export interface SubgraphEdge {
  source:string; target:string; type:string; label:string; provenance?:string
}
export interface SubgraphData {
  nodes:SubgraphNode[]; edges:SubgraphEdge[]
  stats:{node_count:number; edge_count:number; ppr_applied?:boolean}
}
export type AnswerMode = 'auto' | 'agentic' | 'synthesis' | 'extractive'
export interface AgentStep {
  step: number
  tool?: string
  action?: string
  args?: Record<string, unknown>
  status?: 'ok' | 'error'
  elapsed_ms: number
  evidence_added?: number
  evidence_total?: number
}
export interface MemoryFact {
  id: number
  fact_key: string
  fact_value: string
  display_label: string
  status: 'active' | 'superseded' | 'deleted'
  source_query?: string | null
  created_at?: string | null
  superseded_at?: string | null
}
export interface ClaimAudit {
  claim: string
  citations: string[]
  status: 'supported' | 'weak' | 'unsupported'
  entailment_score: number | null
  lexical_overlap: number
  numeric_ok: boolean
  missing_numbers: string[]
}
export interface GroundingInfo {
  method: 'source_spans' | 'record_query' | 'abstained' | 'claim_verification' | 'source_spans_fallback' | 'record_fallback'
  verifier?: string
  checked_claims: number
  supported_claims: number
  weak_claims?: number
  unsupported_claims?: number
  support_ratio: number | null
  repaired?: boolean
  claims?: ClaimAudit[]
  spans?: Array<{ evidence_id: string; start: number; end: number; source_record_id: string }>
}
export const TOOL_LABELS: Record<string, string> = {
  resolve_entities: '实体 / 曾用名解析',
  graph_filter_schools: '多跳图谱筛选 / 统计',
  compare_schools_graph: '跨校图谱集合对比',
  lookup_admissions_and_rank: '历史录取 / 一分一段',
  discover_programs_by_goal: '混合向量专业发现',
  search_school_evidence: '分层上下文与原文检索',
}
export interface ChannelRun {channel:string; status:'ok'|'empty'|'timeout'|'error'|'circuit_open'; elapsed_ms:number}
export interface GraphConditions {
  operation: string
  province_name?: string
  city_name?: string
  score_province_name?: string
  honors?: string[]
  major_name?: string
  discipline_name?: string
  year?: number
  category?: string
  degree?: string
  batch?: string
  enrollment_type?: string
  score_scope?: 'school' | 'major'
  score_exact?: number
  score_min?: number
  score_max?: number
  rank_linkage?: boolean
}
export interface RagAnswer {
  answer:string; route:string; entities:Entity[]; citations:string[]; evidence:Evidence[]
  retrieval_trace:Record<string,unknown>; timings:Record<string,number>; usage:Record<string,unknown>
  data_version:string; degraded_reasons:string[]
}
export interface RagStatus {
  structured_available:boolean; semantic_configured:boolean; indexes_ready:boolean
  local_models_present:boolean; evidence_count:number; context_mode:string; notice:string; features?:string[]
  memory_ttl_seconds?:number
  catalog_index_ready?:boolean
  catalog_vectors_ready?:boolean
  agentic_enabled?:boolean
}
export interface ChatFailure {message:string; retryable:boolean; retryAt:number; requestId?:string; login?:boolean}
export interface ChatTurn {
  id:string; question:string; context?:{entity_id:string;name:string;type:string}
  status:'pending'|'streaming'|'answered'|'failed'; started:number
  stageLabel?:string; rewrittenQuery?:string
  agentSteps?:AgentStep[]; appliedMemories?:MemoryFact[]
  liveSubgraph?:SubgraphData; liveEvidence?:Evidence[]
  result?:RagAnswer; error?:ChatFailure
}

export const starters=[
  {label:'语义泛化找专业',question:'我想学自动驾驶感知算法，国内有哪些本科专业有相关培养内容？',hint:'FTS5 + BGE 稠密向量 + Qwen3 混合跨词泛化发现'},
  {label:'Agentic 跨校多跳',question:'前身叫华南工学院的学校和东南大学对比，有哪些共同学科与办学特色？',hint:'自主规划：曾用名反查 → L1/L2 取证 → 跨校对比 + 声明核验'},
  {label:'多跳图谱选校',question:'江苏省有哪些211高校开设国际经济与贸易专业？',hint:'跨省市、层次与专业的多跳图推理'},
  {label:'一分一段联动',question:'2023年北京本科综合600分一分一段对应什么历史位次和同位次高校？',hint:'历史位次换算并联动同位次附近高校记录'},
  {label:'双层记忆体验',question:'我是江苏物理类考生，615分，对机器人和无人机很感兴趣，不考虑民办，有哪些相关本科专业？',hint:'自动写入透明长期偏好记忆，支持后续分数演进与按偏好追问'},
  {label:'曾用名两跳反查',question:'不记得现在的校名了：前身叫江西冶金学院的学校，历史资料能说明什么办学定位？',hint:'Text→Entity→Graph 两阶段隐式实体接地'},
]

/** 对429区分限流和进程预算；不自动重试可能已计费的请求。 */
export function failureFor(error:unknown):ChatFailure {
  const e=axios.isAxiosError(error)?error:undefined
  const status=e?.response?.status,body=e?.response?.data
  const requestId=body?.request_id||e?.response?.headers['x-request-id']
  const retry=Math.min(3600,Math.max(1,Number(e?.response?.headers['retry-after'])||15))
  if(status===401)return {message:'登录已失效，请重新登录后提问。',retryable:false,retryAt:0,requestId,login:true}
  if(status===429){const budget=String(body?.message||'').includes('预算');return {message:budget?'当前问答调用额度已用完，请联系维护者。仍可使用高校检索和录取数据。':`提问较频繁或上一个问题仍在处理，请约${retry}秒后再试。`,retryable:!budget,retryAt:Date.now()+retry*1000,requestId}}
  if(status===422)return {message:'问题格式无效，请填写2–300字，并检查所选资料对象。',retryable:false,retryAt:0,requestId}
  if(status===409)return {message:'资料版本暂不一致，已停止生成。请稍后再试或通过详情页查看原始资料。',retryable:true,retryAt:Date.now()+15000,requestId}
  if(e?.code==='ECONNABORTED'||status===504)return {message:'等待超时，原请求可能仍在处理。问题已保留，请稍后手动重试，避免重复提交。',retryable:true,retryAt:Date.now()+30000,requestId}
  return {message:status===502||status===503?'问答服务暂时不可用。问题已保留，可稍后重试，也可先浏览高校、专业或录取数据。':'连接暂时中断，问题已保留。检查网络后可手动重试。',retryable:true,retryAt:Date.now()+5000,requestId}
}

export function failureFromStatus(status:number,message?:string,requestId?:string,retryAfter?:number):ChatFailure {
  const retry=Math.min(3600,Math.max(1,retryAfter||15))
  if(status===401)return {message:'登录已失效，请重新登录后提问。',retryable:false,retryAt:0,requestId,login:true}
  if(status===429){const budget=String(message||'').includes('预算');return {message:budget?'当前问答调用额度已用完，请联系维护者。仍可使用高校检索和录取数据。':`提问较频繁或上一个问题仍在处理，请约${retry}秒后再试。`,retryable:!budget,retryAt:Date.now()+retry*1000,requestId}}
  if(status===422)return {message:message||'问题格式无效，请填写2–300字，并检查所选资料对象。',retryable:false,retryAt:0,requestId}
  if(status===409)return {message:'资料版本暂不一致，已停止生成。请稍后再试或通过详情页查看原始资料。',retryable:true,retryAt:Date.now()+15000,requestId}
  if(status===504)return {message:'等待超时，原请求可能仍在处理。问题已保留，请稍后手动重试，避免重复提交。',retryable:true,retryAt:Date.now()+30000,requestId}
  return {message:message||(status===502||status===503?'问答服务暂时不可用。问题已保留，可稍后重试，也可先浏览高校、专业或录取数据。':'连接暂时中断，问题已保留。检查网络后可手动重试。'),retryable:true,retryAt:Date.now()+5000,requestId}
}

export function entityPath(entity:{entity_id:string;entity_type?:string;type?:string}) {
  if(!/^[a-f0-9-]{36}$/i.test(entity.entity_id))return null
  const type=entity.entity_type||entity.type
  return type==='University'?'/universities/'+entity.entity_id:type==='MajorConcept'||type==='MajorOffering'?'/majors/'+entity.entity_id:null
}

/** 引用与粗体按小片段渲染，所有正文由Vue转义；不使用v-html执行模型返回的HTML。 */
export function answerParts(result:RagAnswer){
  return result.answer.split(/(\[[^\[\]\n]+\]|\*\*[^*\n]+\*\*)/g).filter(Boolean).map(text=>{
    const id=text.slice(1,-1),number=result.citations.indexOf(id)+1
    return number>0&&result.evidence.some(e=>e.evidence_id===id)?{text:String(number),kind:'citation',id}:text.startsWith('**')&&text.endsWith('**')?{text:text.slice(2,-2),kind:'bold',id:''}:{text,kind:'text',id:''}
  })
}
