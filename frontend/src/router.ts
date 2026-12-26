import { createRouter, createWebHistory } from 'vue-router'
import HealthView from './views/HealthView.vue'
import HomeView from './views/HomeView.vue'
const CatalogView=()=>import('./views/CatalogView.vue')
const DetailView=()=>import('./views/DetailView.vue')
const LoginView=()=>import('./views/LoginView.vue')
const GraphView=()=>import('./views/GraphView.vue')
const ScoresView=()=>import('./views/ScoresView.vue')
const AccountView=()=>import('./views/AccountView.vue')
import { useAuthStore } from './stores/auth'

const router=createRouter({
  history: createWebHistory(),
  scrollBehavior(to,_from,saved){return saved||(to.hash?{el:to.hash,top:24}:{top:0})},
  routes: [
    { path: '/', component: HomeView },
    { path:'/status',component:HealthView },
    {path:'/login',component:LoginView},
    {path:'/universities',component:CatalogView,props:{kind:'universities'}},
    {path:'/universities/:id',component:DetailView},
    {path:'/majors',component:CatalogView,props:{kind:'majors'}},
    {path:'/majors/:id',component:DetailView},
    {path:'/graph',component:GraphView}, {path:'/scores',component:ScoresView},
    {path:'/map',component:()=>import('./views/MapView.vue')},
    {path:'/fractional',component:()=>import('./views/FractionalView.vue')},
    {path:'/account',component:AccountView,meta:{private:true}},
    {path:'/chat',component:()=>import('./views/ChatView.vue')},
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})
router.beforeEach(async to=>{const auth=useAuthStore();if(!auth.checked)await auth.refresh();if(to.meta.private&&!auth.user)return {path:'/login',query:{redirect:to.fullPath}}})
export default router
