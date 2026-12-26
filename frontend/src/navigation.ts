/** 导航按用户任务组织；地图、图谱和分段表作为当前任务的后续工具。 */
export const primaryNavigation=[
  {path:'/',label:'发现',icon:'⌂'},
  {path:'/universities',label:'高校检索',icon:'▥'},
  {path:'/majors',label:'专业查询',icon:'▤'},
  {path:'/scores',label:'录取数据',icon:'↗'},
  {path:'/chat',label:'AI 问答',icon:'✧'},
]
export function areaFor(path:string,from?:unknown){
  if(path==='/chat')return '/chat'
  if(path.startsWith('/scores')||path==='/fractional')return '/scores'
  if(path.startsWith('/majors')||(path==='/graph'&&from==='majors'))return '/majors'
  if(path.startsWith('/universities')||path==='/map'||path==='/graph')return '/universities'
  return path
}
export function contextualNavigation(area:string){
  if(area==='/universities')return [{path:'/universities',label:'条件筛选'},{path:'/map',label:'地图找校'}]
  if(area==='/scores')return [{path:'/scores',label:'历史录取分数'},{path:'/fractional',label:'一分一段表'}]
  return []
}
