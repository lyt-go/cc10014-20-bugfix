import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'
import SafetyBriefingView from '@/views/SafetyBriefingView.vue'
import StartPermitView from '@/views/StartPermitView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/safety_briefing', name: 'safety_briefing', component: SafetyBriefingView },
    { path: '/start_permit', name: 'start_permit', component: StartPermitView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
