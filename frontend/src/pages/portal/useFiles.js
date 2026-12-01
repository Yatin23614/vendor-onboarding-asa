// The PDFs a vendor has chosen, kept in React state only (never in browser storage), checked as they are chosen.
import { useCallback, useState } from 'react'
import { fileProblem } from './steps.js'

export default function useFiles() {
  const [files, setFiles] = useState({})
  const [fileErrors, setFileErrors] = useState({})

  const choose = useCallback((doc, event) => {
    const file = event.target.files?.[0]
    if (!file) return
    const problem = fileProblem(file)
    if (problem) {
      event.target.value = ''
      setFiles((f) => { const next = { ...f }; delete next[doc]; return next })
      setFileErrors((e) => ({ ...e, [doc]: problem }))
    } else {
      setFiles((f) => ({ ...f, [doc]: file }))
      setFileErrors((e) => { const next = { ...e }; delete next[doc]; return next })
    }
  }, [])

  const remove = useCallback((doc) => {
    setFiles((f) => { const next = { ...f }; delete next[doc]; return next })
    setFileErrors((e) => { const next = { ...e }; delete next[doc]; return next })
  }, [])

  return { files, fileErrors, choose, remove, clearError: (doc) => setFileErrors((e) => { const n = { ...e }; delete n[doc]; return n }) }
}
