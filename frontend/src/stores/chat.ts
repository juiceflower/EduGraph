import { defineStore } from 'pinia'
import { ref,computed,watch } from 'vue'
import {
  failureFromStatus,
  type AgentStep,
  type AnswerMode,
  type ChatTurn,
  type Evidence,
  type MemoryFact,
  type RagAnswer,
  type SubgraphData,
} from '../chat'
import { useAuthStore } from './auth'
import { api, data, type Items } from '../api'

export const useChatStore=defineStore('chat',()=>{
  const auth=useAuthStore(),turns=ref<ChatTurn[]>([]),draft=ref('')
  const context=ref<{entity_id:string;name:string;type:string}>()
  const multiTurn=ref(true)
  const answerMode=ref<AnswerMode>('auto')
  const conversationId=ref<string>()
  const clearing=ref(false),clearError=ref('')
  const longTermMemories=ref<MemoryFact[]>([]),memoriesLoading=ref(false),showMemoryHistory=ref(false)
  const pending=computed(()=>clearing.value||turns.value.some(t=>t.status==='pending'||t.status==='streaming'))
  const hasConversation=computed(()=>!!conversationId.value)
  const storageKey=(userId:string|number)=>`edugraph:chat:${userId}`

  async function loadMemories(includeHistory = showMemoryHistory.value){
    if(!auth.user){longTermMemories.value=[];return}
    memoriesLoading.value=true
    try{
      longTermMemories.value=(await data<Items<MemoryFact>>('/rag/memory', includeHistory ? { include_history: true } : undefined)).items||[]
    }catch{
      /* 长期记忆面板非阻断，加载失败时静默保留上次状态 */
    }finally{memoriesLoading.value=false}
  }

  watch(showMemoryHistory,(next)=>{if(auth.user)loadMemories(next)})

  async function deleteMemory(id:number){
    if(!auth.user)return
    try{
      await api.delete(`/rag/memory/${id}`,{quiet:true})
      longTermMemories.value=longTermMemories.value.filter(m=>m.id!==id)
    }catch{}
  }

  async function clearLongTermMemories(){
    if(!auth.user)return
    try{
      await api.delete('/rag/memory',{quiet:true})
      longTermMemories.value=[]
    }catch{}
  }

  watch(()=>auth.user?.id,(next,previous)=>{
    if(previous&&previous!==next){
      sessionStorage.removeItem(storageKey(previous))
      turns.value=[];draft.value='';context.value=undefined;clearError.value=''
    }
    conversationId.value=next?sessionStorage.getItem(storageKey(next))||undefined:undefined
    multiTurn.value=!next||sessionStorage.getItem(`${storageKey(next)}:memory`)!=='off'
    const savedMode=next?sessionStorage.getItem(`${storageKey(next)}:mode`):null
    answerMode.value=(savedMode==='agentic'||savedMode==='synthesis'||savedMode==='extractive')?savedMode:'auto'
    if(next)loadMemories()
    else longTermMemories.value=[]
  },{flush:'sync',immediate:true})

  watch(multiTurn,enabled=>{
    if(auth.user)sessionStorage.setItem(`${storageKey(auth.user.id)}:memory`,enabled?'on':'off')
  },{flush:'sync'})

  watch(answerMode,mode=>{
    if(auth.user)sessionStorage.setItem(`${storageKey(auth.user.id)}:mode`,mode)
  },{flush:'sync'})

  async function send(existing?:ChatTurn){
    const question=(existing?.question||draft.value).trim(),userId=auth.user?.id
    if(pending.value||!userId||question.length<2||question.length>300)return
    if(existing&&(!existing.error?.retryable||existing.error.retryAt>Date.now()))return
    const turn:ChatTurn=existing||{id:crypto.randomUUID(),question,context:context.value?{...context.value}:undefined,status:'pending',started:Date.now()}
    if(!existing){turns.value.push(turn);draft.value=''}
    const active=turns.value.find(t=>t.id===turn.id)!
    active.status='pending'
    active.error=undefined
    active.started=Date.now()
    active.stageLabel='正在连接 Agentic GraphRAG 推理管线…'
    active.rewrittenQuery=undefined
    active.agentSteps=[]
    active.appliedMemories=[]
    active.liveSubgraph=undefined
    active.liveEvidence=undefined

    const controller=new AbortController()
    const timeoutId=setTimeout(()=>controller.abort(),115000)

    try{
      if(multiTurn.value&&!conversationId.value){
        conversationId.value=crypto.randomUUID()
        sessionStorage.setItem(storageKey(userId),conversationId.value)
      }
      const response=await fetch('/api/v1/rag/query/stream',{
        method:'POST',
        credentials:'same-origin',
        headers:{'Content-Type':'application/json','Accept':'text/event-stream'},
        body:JSON.stringify({
          query:question,
          entity_id:turn.context?.entity_id||null,
          conversation_id:multiTurn.value?conversationId.value:null,
          use_memory:multiTurn.value,
          answer_mode:answerMode.value,
        }),
        signal:controller.signal,
      })

      if(auth.user?.id!==userId||!turns.value.includes(active))return

      if(!response.ok||!response.body){
        const reqId=response.headers.get('x-request-id')||undefined
        const retryAfter=Number(response.headers.get('retry-after'))||undefined
        let msg:string|undefined
        try{const body=await response.json();msg=body?.message}catch{}
        active.error=failureFromStatus(response.status,msg,reqId,retryAfter)
        active.status='failed'
        return
      }

      const reader=response.body.getReader()
      const decoder=new TextDecoder('utf-8')
      let buffer=''
      let finished=false

      const processBlock=(block:string)=>{
        const lines=block.split(/\r?\n/)
        let eventName='message'
        const dataLines:string[]=[]
        for(const line of lines){
          if(line.startsWith('event:'))eventName=line.slice(6).trim()
          else if(line.startsWith('data:'))dataLines.push(line.slice(5).trim())
        }
        if(!dataLines.length)return
        let payload:any
        try{payload=JSON.parse(dataLines.join('\n'))}catch{return}
        if(auth.user?.id!==userId||!turns.value.includes(active))return

        if(eventName==='stage'){
          active.stageLabel=payload.label||active.stageLabel
          if(payload.rewritten_query)active.rewrittenQuery=payload.rewritten_query
        }else if(eventName==='agent_step'){
          active.agentSteps=[...(active.agentSteps||[]),payload as AgentStep]
        }else if(eventName==='trace'){
          if(payload.rewritten_query)active.rewrittenQuery=payload.rewritten_query
          if(payload.subgraph)active.liveSubgraph=payload.subgraph as SubgraphData
          if(Array.isArray(payload.evidence))active.liveEvidence=payload.evidence as Evidence[]
          if(Array.isArray(payload.applied_memories))active.appliedMemories=payload.applied_memories as MemoryFact[]
        }else if(eventName==='done'){
          active.result=payload as RagAnswer
          active.status='answered'
          active.stageLabel=undefined
          finished=true
          const mem=payload?.retrieval_trace?.memory
          if(mem&&Array.isArray(mem.long_term_updated)&&mem.long_term_updated.length){
            loadMemories()
          }
        }else if(eventName==='error'){
          active.error=failureFromStatus(payload.status||502,payload.message,payload.request_id)
          active.status='failed'
          finished=true
        }
      }

      while(true){
        const {value,done}=await reader.read()
        if(done)break
        buffer+=decoder.decode(value,{stream:true})
        let sepIndex=buffer.indexOf('\n\n')
        while(sepIndex!==-1){
          const block=buffer.slice(0,sepIndex)
          buffer=buffer.slice(sepIndex+2)
          if(block.trim())processBlock(block)
          sepIndex=buffer.indexOf('\n\n')
        }
      }
      if(buffer.trim())processBlock(buffer)

      if(!finished&&auth.user?.id===userId&&turns.value.includes(active)){
        active.error=failureFromStatus(502,'流式连接提前中断，请手动重试。')
        active.status='failed'
      }
    }catch(error:any){
      if(auth.user?.id!==userId||!turns.value.includes(active))return
      const aborted=error?.name==='AbortError'
      active.error=failureFromStatus(aborted?504:0,aborted?'等待超时，原请求可能仍在处理。问题已保留，请稍后手动重试。':undefined)
      active.status='failed'
    }finally{
      clearTimeout(timeoutId)
    }
  }

  async function clear(){
    if(pending.value)return false
    const userId=auth.user?.id,id=conversationId.value
    clearError.value=''
    clearing.value=true
    try{
      if(id&&userId)await api.delete(`/rag/conversations/${encodeURIComponent(id)}/memory`,{quiet:true})
      if(auth.user?.id!==userId)return false
      if(userId)sessionStorage.removeItem(storageKey(userId))
      conversationId.value=undefined
      turns.value=[];draft.value=''
      return true
    }catch{
      clearError.value='暂时无法清除会话记忆，请稍后重试。'
      return false
    }finally{clearing.value=false}
  }
  return {
    turns,draft,context,multiTurn,answerMode,pending,hasConversation,clearing,clearError,
    longTermMemories,memoriesLoading,showMemoryHistory,loadMemories,deleteMemory,clearLongTermMemories,send,clear,
  }
})
