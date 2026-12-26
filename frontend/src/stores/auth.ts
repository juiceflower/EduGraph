import { defineStore } from 'pinia'
import { api,type User,type Envelope } from '../api'
export const useAuthStore=defineStore('auth',{
  state:()=>({user:null as User|null,checked:false}),
  actions:{
    async refresh(){ try{this.user=(await api.get<Envelope<User>>('/auth/me',{quiet:true})).data.data}catch{this.user=null}finally{this.checked=true} },
    async login(username:string,password:string){this.user=(await api.post<Envelope<User>>('/auth/login',{username,password})).data.data;this.checked=true},
    async logout(){await api.post('/auth/logout');this.user=null}
  }
})
