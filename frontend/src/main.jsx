import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createBrowserRouter, RouterProvider } from 'react-router-dom'
import App from './App.jsx'
import { AuthProvider } from './auth.jsx'
import './index.css'
import './reference-theme.css'

// A data router, so a page can ask before the person leaves it (useBlocker).
const router = createBrowserRouter([{ path: '*', element: <AuthProvider><App /></AuthProvider> }])

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <RouterProvider router={router} />
  </StrictMode>,
)
