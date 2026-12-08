<template>
  <header class="topbar">
    <div class="topbar-inner">
      <div class="brand-group">
        <router-link to="/" class="brand" aria-label="Highlyte home">
          <img src="/logo-mark.svg" alt="" class="brand-mark" width="28" height="28" />
          <span class="brand-label">Highlyte</span>
        </router-link>
        <nav class="tabs">
          <router-link to="/" class="tab" exact-active-class="tab-active">New</router-link>
          <router-link
            to="/projects"
            class="tab"
            active-class="tab-active"
            :class="{ 'tab-active': route.path.startsWith('/jobs/') }"
          >Projects</router-link>
          <!-- A clips page belongs to a project, so the Projects tab stays highlighted there. -->
          <router-link v-if="auth.isAdmin" to="/team" class="tab" active-class="tab-active">Team</router-link>
        </nav>
      </div>
      <div class="right-group">
        <router-link v-if="route.name !== 'home'" to="/" class="btn btn-primary new-btn">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>
          <span class="new-label">New project</span>
        </router-link>
        <button type="button" class="btn btn-ghost theme-btn" :aria-label="theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'"
          :title="theme === 'dark' ? 'Light mode' : 'Dark mode'" @click="toggleTheme">
          <svg v-if="theme === 'dark'" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>
          <svg v-else width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z"/></svg>
        </button>
        <div class="account">
          <button class="btn btn-secondary" :aria-expanded="menuOpen" @click="menuOpen = !menuOpen">
            <span class="account-label">{{ auth.me?.team.name || 'Account' }}</span>
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>
          </button>
          <Transition name="pop">
            <div v-if="menuOpen" class="account-menu card" role="menu">
              <div class="account-email faint">{{ auth.me?.user.email }}</div>
              <router-link to="/settings" class="btn btn-ghost menu-link" role="menuitem" @click="menuOpen = false">Settings</router-link>
              <button class="btn btn-ghost logout" role="menuitem" @click="onLogout">Log out</button>
            </div>
          </Transition>
        </div>
      </div>
    </div>
  </header>
</template>

<script setup>
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { savedTheme, setTheme } from '../utils/theme'
import { useAuthStore } from '../stores/authStore'
import { useJobStore } from '../stores/jobStore'

const route = useRoute()
const router = useRouter()
const theme = ref(savedTheme())
function toggleTheme() {
  theme.value = theme.value === 'dark' ? 'light' : 'dark'
  setTheme(theme.value)
}
const auth = useAuthStore()
const jobStore = useJobStore()
const menuOpen = ref(false)

async function onLogout() {
  menuOpen.value = false
  await auth.logout()
  jobStore.stopPolling()
  jobStore.$reset() // don't show this account's clips to the next person
  jobStore.clearSaveTracking()
  router.replace('/login')
}
</script>

<style scoped>
.topbar {
  height: 56px;
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  position: sticky;
  top: 0;
  z-index: 40;
  display: flex;
  align-items: center;
  padding: 0 16px;
}
@media (min-width: 768px) { .topbar { padding: 0 24px; } }
.topbar-inner {
  max-width: 1120px;
  margin: 0 auto;
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}
.brand-group { display: flex; align-items: center; gap: 24px; }
.brand {
  display: flex;
  align-items: center;
  gap: 8px;
  font-family: var(--font-brand);
  font-size: 20px;
  font-weight: 600;
  color: var(--ink);
  text-decoration: none;
}
.brand-mark { display: block; width: 28px; height: 28px; }
.tabs { display: flex; gap: 4px; }
.tab {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--ink-soft);
  text-decoration: none;
  padding: 6px 12px;
  border-radius: 8px;
  transition: color var(--ease), background var(--ease);
}
.tab:hover { color: var(--ink); background: var(--accent-soft); }
.tab-active { color: var(--accent-text); background: var(--accent-soft); }
.right-group { display: flex; align-items: center; gap: 12px; flex: 1; min-width: 0; justify-content: flex-end; }
.new-btn { text-decoration: none; }
.theme-btn { width: 36px; padding: 0; }
@media (max-width: 640px) { .new-label { display: none; } .new-btn { width: 36px; padding: 0; } }
.account { position: relative; flex-shrink: 0; }
.account-menu {
  position: absolute; right: 0; top: calc(100% + 6px); min-width: 200px; padding: 10px;
  box-shadow: var(--shadow-pop); z-index: 30; background: var(--surface-raised);
}
.account-email { padding: 4px 6px 10px; border-bottom: 1px solid var(--border); margin-bottom: 8px; word-break: break-all; font-size: 12.5px; }
.menu-link, .logout { width: 100%; justify-content: flex-start; text-decoration: none; }
.menu-link { margin-bottom: 4px; }
.account-label { max-width: 96px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

@media (max-width: 640px) {
  .topbar-inner { gap: 8px; }
  .brand-group { gap: 12px; }
  .brand-label { display: none; }
  .tab { padding: 0 8px; font-size: 12.5px; }
  /* An admin with a long team name must still fit: brand mark (28) + gap (12)
     + Home/Projects/Team tabs (~46 + 75 + 46 with 4px gaps = ~175) = ~215,
     + topbar-inner gap (8) + account button (padding 8+8 + label 64 + icon
     14 + btn gap 6 + border 2 = ~102) = ~325px, inside the 343px available
     at a 375px viewport (375 - 2*16 .topbar padding). */
  .account .btn { padding: 0 8px; }
  .account-label { max-width: 64px; }
}
</style>
