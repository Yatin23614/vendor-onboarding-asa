export const MOODS = ['idle', 'worried', 'happy', 'thinking']

// Only an explicit failed Next attempt can make Pip sad. Suggestions and chat
// responses can still carry useful text without making an unfinished form look wrong.
export function faceMood(mood, validationProblem) {
  if (validationProblem) return 'worried'
  return MOODS.includes(mood) && mood !== 'worried' ? mood : 'idle'
}
