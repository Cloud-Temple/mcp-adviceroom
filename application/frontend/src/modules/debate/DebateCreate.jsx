/**
 * DebateCreate — Formulaire de création d'un débat.
 *
 * L'utilisateur :
 * 1. Tape sa question
 * 2. Sélectionne les LLMs participants (2-5)
 * 3. Lance le débat → redirigé vers la vue temps réel
 */
import { useState, useEffect } from 'react'
import useHttpClient from '../../hooks/useHttpClient'

export default function DebateCreate({ onCreated }) {
  const { get, post, loading, error } = useHttpClient()
  const [question, setQuestion] = useState('')
  const [models, setModels] = useState([])
  const [selected, setSelected] = useState([])

  useEffect(() => {
    let active = true
    get('/providers').then(({ categories, default_category: defaultCategory }) => {
      if (!active) return
      const entries = Object.entries(categories).flatMap(([category, value]) =>
        value.models.map((model) => ({ ...model, category, icon: value.icon }))
      )
      const defaults = entries.filter((model) => model.default)
      const primary = defaults.find((model) => model.category === defaultCategory)
      const secondary = defaults.find((model) => model.category !== defaultCategory)
      setModels(entries)
      setSelected([primary, secondary].filter(Boolean).map((model) => model.id))
    }).catch(() => { /* Erreur affichée par le formulaire. */ })
    return () => { active = false }
  }, [get])

  /** Toggle un modèle dans la sélection. */
  const toggleModel = (modelId) => {
    setSelected((prev) => {
      if (prev.includes(modelId)) {
        return prev.filter((m) => m !== modelId)
      }
      if (prev.length >= 5) return prev // Max 5
      return [...prev, modelId]
    })
  }

  /** Soumet le formulaire → crée le débat via l'API. */
  const handleSubmit = async (e) => {
    e.preventDefault()
    if (!question.trim() || selected.length < 2) return

    try {
      const participants = selected.map((modelId) => {
        const model = models.find(({ id }) => id === modelId)
        return { provider: model.provider, model: modelId }
      })

      const data = await post('/debates', { question, participants })

      onCreated({
        id: data.debate_id,
        streamUrl: data.stream_url,
      })
    } catch (err) {
      // Erreur affichée via useHttpClient
    }
  }

  return (
    <form onSubmit={handleSubmit} className="bg-white rounded-xl shadow-sm border border-gray-200 p-6">
      <h2 className="text-lg font-semibold text-gray-700 mb-4">
        🏛️ Nouveau débat
      </h2>

      {/* Question */}
      <div className="mb-4">
        <label className="block text-sm font-medium text-gray-600 mb-1">
          Votre question
        </label>
        <textarea
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="Ex: Faut-il migrer notre infrastructure vers Kubernetes ?"
          rows={3}
          className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-primary-500 focus:border-primary-500 resize-none"
        />
      </div>

      {/* Sélection des LLMs */}
      <div className="mb-4">
        <label className="block text-sm font-medium text-gray-600 mb-2">
          Participants ({selected.length}/5)
        </label>
        <div className="grid grid-cols-2 md:grid-cols-3 gap-2">
          {models.map((m) => (
            <button
              key={m.id}
              type="button"
              onClick={() => toggleModel(m.id)}
              className={`px-3 py-2 text-sm rounded-lg border transition-all text-left ${
                selected.includes(m.id)
                  ? 'border-primary-500 bg-primary-50 text-primary-700 font-medium'
                  : 'border-gray-200 bg-white text-gray-600 hover:border-gray-300'
              }`}
            >
              {m.icon} {m.display_name}
            </button>
          ))}
        </div>
      </div>

      {/* Erreur */}
      {error && (
        <div className="mb-4 p-3 bg-red-50 text-red-700 rounded-lg text-sm">
          ⚠️ {error}
        </div>
      )}

      {/* Bouton submit */}
      <button
        type="submit"
        disabled={loading || !question.trim() || selected.length < 2}
        className="w-full py-3 bg-primary-600 text-white rounded-lg font-medium hover:bg-primary-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
      >
        {loading ? '⏳ Création...' : `🚀 Lancer le débat (${selected.length} LLMs)`}
      </button>
    </form>
  )
}
