import { defineStore } from 'pinia'
import { ref,computed,watch } from 'vue'
import { failureFromStatus,type ChatTurn,type RagAnswer,type SubgraphData,type Evidence } from '../chat'
import { useAuthStore } from './auth'

export const useChatStore=defineStore('chat',()=>{
  const auth=useAuthStore(),turns=ref<ChatTurn[]>([]),draft=ref('')
  const context=ref<{entity_id:string;name:string;type:string}>()
  const multiTurn=ref(true)
  const pending=computed(()=>turns.value.some(t=>t.status==='pending'||t.status==='streaming'))

  // 内容仅在内存里保留；离开问答页再返回仍能阅读，退出或换账号立即清空。
  watch(()=>auth.user?.id,(next,previous)=>{
    if(previous&&previous!==next){turns.value=[];draft.value='';context.value=undefined}
  },{flush:'sync'})

  function buildHistory(excludeId:string){
    if(!multiTurn.value)return []
    return turns.value
      .filter(t=>t.id!==excludeId&&t.status==='answered'&&t.result)
      .slice(-4)
      .map(t=>({
        query:t.question,
        entities:(t.result?.entities||[]).slice(0,6).map(e=>({
          entity_id:e.entity_id,
          name:e.name,
          type:e.type||'University',
        })),
      }))
  }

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
    active.stageLabel='正在连接 GraphRAG 推理管线…'
    active.rewrittenQuery=undefined
    active.streamText=''
    active.liveSubgraph=undefined
    active.liveEvidence=undefined

    const controller=new AbortController()
    const timeoutId=setTimeout(()=>controller.abort(),115000)

    try{
      const response=await fetch('/api/v1/rag/query/stream',{
        method:'POST',
        credentials:'same-origin',
        headers:{'Content-Type':'application/json','Accept':'text/event-stream'},
        body:JSON.stringify({
          query:question,
          entity_id:turn.context?.entity_id||null,
          history:buildHistory(active.id),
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
        }else if(eventName==='trace'){
          if(payload.rewritten_query)active.rewrittenQuery=payload.rewritten_query
          if(payload.subgraph)active.liveSubgraph=payload.subgraph as SubgraphData
          if(Array.isArray(payload.evidence))active.liveEvidence=payload.evidence as Evidence[]
        }else if(eventName==='delta'){
          active.status='streaming'
          active.streamText=(active.streamText||'')+(payload.text||'')
        }else if(eventName==='done'){
          active.result=payload as RagAnswer
          active.status='answered'
          active.stageLabel=undefined
          active.streamText=undefined
          finished=true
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

  function clear(){if(!pending.value){turns.value=[];draft.value=''}}
  return {turns,draft,context,multiTurn,pending,send,clear}
})
