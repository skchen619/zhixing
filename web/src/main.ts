import { createPinia } from 'pinia'
import { createApp } from 'vue'

import { ElAside, ElContainer, ElHeader, ElMain, ElMenu, ElMenuItem } from 'element-plus'

import App from './App.vue'
import { router } from './router'

import 'element-plus/dist/index.css'
import './styles/app.css'

// 必须 app.use()/component() 注册组件：只 import CSS 时 el-menu 等会渲染成未知元素，导航点击无效。
// 这里只注册实际用到的 6 个容器/菜单组件（不是 app.use(ElementPlus) 全量引入），
// 打包体积从 ~1MB 降到 ~100KB；页面里的表格/按钮是原生 HTML，不需要更多组件。
const app = createApp(App)
for (const component of [ElContainer, ElAside, ElHeader, ElMain, ElMenu, ElMenuItem]) {
  app.component(component.name as string, component)
}
app.use(createPinia()).use(router).mount('#app')
