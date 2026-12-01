import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import '@fontsource/inter/400.css'
import '@fontsource/inter/500.css'
import '@fontsource/inter/600.css'
import '@fontsource/jetbrains-mono/400.css'
import '@fontsource/jetbrains-mono/500.css'
import '../styles/tokens.css'
import './styles/globals.css'
import { App } from './App'
import { PrintView } from '@/features/meeting/print-view'

// Export > PDF prints this same page in a hidden window: ?print=<meeting id> shows only the summary.
const printId = new URLSearchParams(window.location.search).get('print')

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    {printId ? <PrintView meetingId={printId} /> : <App />}
  </StrictMode>
)
