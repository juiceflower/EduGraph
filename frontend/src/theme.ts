import { ref } from 'vue'

/** 全站共享主题；用户明确选择后持久化，否则跟随系统偏好。 */
const key='edugraph-theme'
const system=window.matchMedia('(prefers-color-scheme: dark)')
function saved(){try{return localStorage.getItem(key)}catch{return null}}
const preference=saved()
export const theme=ref<'light'|'dark'>(preference==='dark'||(preference!=='light'&&system.matches)?'dark':'light')
function apply(){
  document.documentElement.classList.toggle('dark',theme.value==='dark')
  document.documentElement.dataset.theme=theme.value
  document.documentElement.style.colorScheme=theme.value
}
export function toggleTheme(){
  theme.value=theme.value==='dark'?'light':'dark'
  try{localStorage.setItem(key,theme.value)}catch{/* 隐私模式存储不可用时，当前页仍能切换。 */}
  apply()
}
system.addEventListener('change',event=>{if(!saved()){theme.value=event.matches?'dark':'light';apply()}})
apply()
