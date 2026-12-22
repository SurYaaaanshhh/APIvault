import { createFileRoute } from "@tanstack/react-router"
import { Bot, FileText, FlaskConical, Send, Upload } from "lucide-react"
import { useEffect, useState } from "react"

import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"

export const Route = createFileRoute("/_layout/ai")({
  component: AIDashboard,
  head: () => ({
    meta: [{ title: "APIvault AI - APIvault" }],
  }),
})

type ChatMessage = { role: "user" | "assistant"; content: string }
type DocumentItem = { id: string; title: string; status: string }
type TestCaseItem = { id: string; name: string; approved: boolean; status: string }
type ExecutionItem = { id: string; passed: boolean; status_code: number | null; response_time_ms: number }

function AIDashboard() {
  const [message, setMessage] = useState("")
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [loading, setLoading] = useState(false)
  const [documentStatus, setDocumentStatus] = useState("")
  const [testRequirement, setTestRequirement] = useState("Test the items API")
  const [testStatus, setTestStatus] = useState("")
  const [documents, setDocuments] = useState<DocumentItem[]>([])
  const [testCases, setTestCases] = useState<TestCaseItem[]>([])
  const [executions, setExecutions] = useState<ExecutionItem[]>([])
  const apiUrl = import.meta.env.VITE_API_URL || "http://localhost:8000"

  async function refreshData() {
    const token = localStorage.getItem("access_token")
    const headers = { Authorization: `Bearer ${token}` }
    const [documentResponse, testResponse, executionResponse] = await Promise.all([
      fetch(`${apiUrl}/api/v1/ai/documents`, { headers }),
      fetch(`${apiUrl}/api/v1/ai/test-cases`, { headers }),
      fetch(`${apiUrl}/api/v1/ai/executions`, { headers }),
    ])
    if (documentResponse.ok) setDocuments(await documentResponse.json())
    if (testResponse.ok) setTestCases(await testResponse.json())
    if (executionResponse.ok) setExecutions(await executionResponse.json())
  }

  useEffect(() => {
    void refreshData()
  }, [])

  async function uploadDocument(file: File) {
    const token = localStorage.getItem("access_token")
    const form = new FormData()
    form.append("file", file)
    setDocumentStatus("Indexing...")
    const response = await fetch(`${apiUrl}/api/v1/ai/documents`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: form,
    })
    if (!response.ok) {
      setDocumentStatus(`Upload failed (${response.status})`)
      return
    }
    const document = await response.json()
    setDocumentStatus(`${document.title}: indexed`)
    await refreshData()
  }

  async function generateTests() {
    const token = localStorage.getItem("access_token")
    setTestStatus("Generating...")
    const response = await fetch(`${apiUrl}/api/v1/ai/test-cases/generate`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({
        requirement: testRequirement,
        endpoint: "/api/v1/items",
      }),
    })
    if (!response.ok) {
      setTestStatus(`Generation failed (${response.status})`)
      return
    }
    const cases = await response.json()
    setTestStatus(`${cases.length} test cases generated`)
    await refreshData()
  }

  async function sendMessage() {
    const prompt = message.trim()
    if (!prompt || loading) return
    setMessage("")
    setMessages((current) => [...current, { role: "user", content: prompt }])
    setLoading(true)
    try {
      const token = localStorage.getItem("access_token")
      const response = await fetch(`${import.meta.env.VITE_API_URL || "http://localhost:8000"}/api/v1/ai/chat`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ message: prompt }),
      })
      if (!response.ok) throw new Error(`Request failed (${response.status})`)
      const data = await response.json()
      setMessages((current) => [
        ...current,
        { role: "assistant", content: data.message.content },
      ])
    } catch (error) {
      setMessages((current) => [
        ...current,
        {
          role: "assistant",
          content: error instanceof Error ? error.message : "Unable to reach APIvault AI.",
        },
      ])
    } finally {
      setLoading(false)
    }
  }

  async function approveTest(testCaseId: string) {
    const token = localStorage.getItem("access_token")
    await fetch(`${apiUrl}/api/v1/ai/test-cases/${testCaseId}/approve`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({ approved: true }),
    })
    await refreshData()
  }

  async function executeTest(testCaseId: string) {
    const token = localStorage.getItem("access_token")
    setTestStatus("Executing...")
    const response = await fetch(`${apiUrl}/api/v1/ai/test-cases/${testCaseId}/execute`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({ base_url: "http://localhost:8000" }),
    })
    setTestStatus(response.ok ? "Execution completed" : `Execution blocked (${response.status})`)
    await refreshData()
  }

  async function deleteDocument(documentId: string) {
    const token = localStorage.getItem("access_token")
    await fetch(`${apiUrl}/api/v1/ai/documents/${documentId}`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${token}` },
    })
    await refreshData()
  }

  async function downloadReport() {
    const token = localStorage.getItem("access_token")
    const headers = {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
    }
    const response = await fetch(`${apiUrl}/api/v1/ai/reports/generate`, {
      method: "POST",
      headers,
      body: JSON.stringify({ workflow_id: null }),
    })
    if (!response.ok) return
    const report = await response.json()
    const pdfResponse = await fetch(
      `${apiUrl}/api/v1/ai/reports/${report.id}/export/pdf`,
      { headers: { Authorization: `Bearer ${token}` } },
    )
    if (!pdfResponse.ok) return
    const blob = await pdfResponse.blob()
    const url = URL.createObjectURL(blob)
    const link = document.createElement("a")
    link.href = url
    link.download = `apivault-report-${report.id}.pdf`
    link.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div className="grid gap-6 lg:grid-cols-[240px_minmax(0,1fr)]">
      <div className="grid gap-4">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base">
              <FileText className="size-4" /> Documentation
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <label className="flex cursor-pointer items-center gap-2 rounded-md border px-3 py-2 hover:bg-muted">
              <Upload className="size-4" />
              <span>Upload documentation</span>
              <input
                className="hidden"
                type="file"
                accept=".pdf,.md,.markdown,.json,.yaml,.yml,.txt"
                onChange={(event) => {
                  const file = event.target.files?.[0]
                  if (file) void uploadDocument(file)
                }}
              />
            </label>
            {documentStatus && <p className="text-muted-foreground">{documentStatus}</p>}
            {documents.map((document) => (
              <div key={document.id} className="flex items-center justify-between gap-2 rounded border p-2">
                <span className="truncate">{document.title}</span>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => void deleteDocument(document.id)}
                >
                  Delete
                </Button>
              </div>
            ))}
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base">
              <FlaskConical className="size-4" /> Test generation
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <Input
              value={testRequirement}
              onChange={(event) => setTestRequirement(event.target.value)}
              placeholder="Testing requirement"
            />
            <Button className="w-full" onClick={() => void generateTests()}>
              Generate test cases
            </Button>
            {testStatus && <p className="text-sm text-muted-foreground">{testStatus}</p>}
            {testCases.slice(0, 5).map((testCase) => (
              <div key={testCase.id} className="rounded border p-2 text-xs">
                <p className="font-medium">{testCase.name}</p>
                <div className="mt-2 flex gap-2">
                  {!testCase.approved && (
                    <Button size="sm" onClick={() => void approveTest(testCase.id)}>
                      Approve
                    </Button>
                  )}
                  {testCase.approved && (
                    <Button size="sm" variant="secondary" onClick={() => void executeTest(testCase.id)}>
                      Execute
                    </Button>
                  )}
                </div>
              </div>
            ))}
          </CardContent>
        </Card>
        {executions.length > 0 && (
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Execution history</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2 text-xs">
              <Button size="sm" variant="outline" onClick={() => void downloadReport()}>
                Download PDF report
              </Button>
              {executions.slice(0, 5).map((execution) => (
                <div key={execution.id} className="flex justify-between rounded border p-2">
                  <span>{execution.passed ? "Passed" : "Failed"} ({execution.status_code ?? "error"})</span>
                  <span>{Math.round(execution.response_time_ms)} ms</span>
                </div>
              ))}
            </CardContent>
          </Card>
        )}
      </div>

      <Card className="min-h-[520px]">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Bot className="size-5" /> APIvault AI Assistant
          </CardTitle>
        </CardHeader>
        <CardContent className="flex h-[430px] flex-col gap-4">
          <div className="flex-1 space-y-3 overflow-y-auto rounded-md border p-4">
            {messages.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                Ask about an endpoint, generate test cases, explain an error, or request code examples.
              </p>
            ) : (
              messages.map((item, index) => (
                <div
                  key={index}
                  className={`max-w-[85%] rounded-lg px-3 py-2 text-sm ${
                    item.role === "user"
                      ? "ml-auto bg-primary text-primary-foreground"
                      : "bg-muted"
                  }`}
                >
                  {item.content}
                </div>
              ))
            )}
          </div>
          <form
            className="flex gap-2"
            onSubmit={(event) => {
              event.preventDefault()
              void sendMessage()
            }}
          >
            <Input
              value={message}
              onChange={(event) => setMessage(event.target.value)}
              placeholder="Ask APIvault AI..."
              disabled={loading}
            />
            <Button type="submit" size="icon" disabled={loading}>
              <Send className="size-4" />
            </Button>
          </form>
        </CardContent>
      </Card>
    </div>
  )
}
