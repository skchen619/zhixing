import { createPinia } from 'pinia'
import { createApp } from 'vue'

import App from './App.vue'
import { router } from './router'

import 'element-plus/dist/index.css'
import './styles/app.css'

createApp(App).use(createPinia()).use(router).mount('#app')
