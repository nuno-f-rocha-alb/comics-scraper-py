import { useRef, useState } from "react"
import { Link, useSearchParams } from "react-router-dom"
import { useQuery } from "@tanstack/react-query"
import { toast } from "sonner"
import { CheckCircle2, Loader2, Search, Trash2, Upload, XCircle } from "lucide-react"
import {
  commitImport, discardImport, getImportStatus, getReadingListDetail, listAllSeries, metronSearch, resolveImport,
  uploadImportFile, type ImportCommitItem, type ImportRow, type MetronResult,
} from "@/lib/api"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Checkbox } from "@/components/ui/checkbox"
import { Badge } from "@/components/ui/badge"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { cn } from "@/lib/utils"

// One value per series choice: "local:<id>" | "metron:<id>" | "new" | "".
type Row = ImportRow & {
  choice: string
  number: string
  overwrite: boolean
  metron: MetronResult[]
  newSeries: { publisher: string; name: string; year: string }
}

const toRow = (r: ImportRow): Row => ({
  ...r,
  choice: r.match.series_id ? `local:${r.match.series_id}` : r.match.metron_series_id ? `metron:${r.match.metron_series_id}` : "",
  number: r.detected.number ?? "",
  overwrite: false,
  metron: r.match.metron,
  newSeries: { publisher: r.detected.publisher ?? "", name: r.detected.series, year: r.detected.year ? String(r.detected.year) : "" },
})

export function Import() {
  const [params] = useSearchParams()
  const listId = Number(params.get("list")) || 0
  const [rows, setRows] = useState<Row[]>([])
  const [uploading, setUploading] = useState<string[]>([])
  const fileInput = useRef<HTMLInputElement>(null)

  const list = useQuery({ queryKey: ["reading-list", listId], queryFn: () => getReadingListDetail(listId), enabled: listId > 0 })
  const status = useQuery({
    queryKey: ["import-status"],
    queryFn: getImportStatus,
    refetchInterval: (q) => (q.state.data?.running === false ? false : 1500),
  })
  // every library series, so a file can go to one the filename didn't match by name
  const library = useQuery({ queryKey: ["series-all"], queryFn: listAllSeries, staleTime: 60_000 })
  const results = new Map(status.data?.items.map((i) => [i.token, i]))
  const missing = list.data?.items.filter((i) => i.status === "missing" || i.status === "untracked") ?? []

  const patch = (token: string, p: Partial<Row>) => setRows((rs) => rs.map((r) => (r.token === token ? { ...r, ...p } : r)))

  const upload = async (files: FileList | File[]) => {
    for (const f of Array.from(files)) {
      setUploading((u) => [...u, f.name])
      try {
        const row = await uploadImportFile(f)
        setRows((rs) => [...rs, toRow(row)])
      } catch (e) {
        toast.error(`${f.name}: ${(e as Error).message}`)
      } finally {
        setUploading((u) => u.filter((n) => n !== f.name))
      }
    }
  }

  // Refresh title/date/"already in library" when the series or number changes.
  const refresh = (r: Row, choice: string, number: string) => {
    const [kind, id] = choice.split(":")
    if (!number || (kind !== "local" && kind !== "metron")) return
    resolveImport(r.token, { [kind === "local" ? "series_id" : "metron_series_id"]: Number(id), number })
      .then((x) => patch(r.token, { metadata: x.metadata, exists: x.exists }))
      .catch(() => patch(r.token, { metadata: null }))
  }

  const pickLibrary = (r: Row, v: string) => {
    const s = library.data?.find((x) => String(x.id) === v)
    if (!s) return
    const local = r.match.local.some((l) => l.id === s.id)
      ? r.match.local
      : [...r.match.local, { id: s.id, publisher: s.publisher, name: s.series_name, year: s.year }]
    const choice = `local:${s.id}`
    patch(r.token, { choice, match: { ...r.match, local } })
    refresh(r, choice, r.number)
  }

  const searchMetron = async (r: Row) => {
    try {
      const res = await metronSearch(r.newSeries.name || r.detected.series)
      patch(r.token, { metron: res.results })
      if (!res.results.length) toast.info("No Metron results")
    } catch (e) {
      toast.error(`Metron search failed: ${(e as Error).message}`)
    }
  }

  const itemOf = (r: Row): ImportCommitItem | null => {
    if (!r.number.trim()) return null
    const [kind, id] = r.choice.split(":")
    const base = { token: r.token, number: r.number.trim(), overwrite: r.overwrite }
    if (kind === "local") return { ...base, series_id: Number(id) }
    if (kind === "metron") return { ...base, metron_series_id: Number(id) }
    const y = Number(r.newSeries.year)
    if (r.choice === "new" && r.newSeries.name.trim() && r.newSeries.publisher.trim() && y > 0)
      return { ...base, new_series: { publisher: r.newSeries.publisher, series_name: r.newSeries.name, year: y } }
    return null
  }
  const ready = rows.filter((r) => !results.has(r.token) && itemOf(r) && (!r.exists || r.overwrite))

  const confirm = async () => {
    try {
      await commitImport(ready.map((r) => itemOf(r)!))
      // the server forgets the previous batch's results on commit — drop those rows too
      setRows((rs) => rs.filter((r) => !results.has(r.token)))
      status.refetch()
    } catch (e) {
      toast.error((e as Error).message)
    }
  }

  const remove = (token: string) => {
    discardImport(token).catch(() => {})
    setRows((rs) => rs.filter((r) => r.token !== token))
  }

  return (
    <>
      <h1 className="mb-1 text-xl font-bold">Import comics</h1>
      <p className="mb-4 text-sm text-muted-foreground">
        Upload .cbz / .cbr files you found yourself. The series and issue are detected, checked against Metron, then
        tagged, renamed and installed. A series that doesn’t exist yet is created <strong>paused</strong>.
      </p>

      {listId > 0 && missing.length > 0 && (
        <Card className="mb-4 p-3 text-sm">
          <div className="mb-2 font-medium">Missing from “{list.data?.name}” ({missing.length})</div>
          <div className="flex max-h-32 flex-wrap gap-1.5 overflow-auto">
            {missing.map((m) => (
              <Badge key={m.order} variant="outline">{m.series_name} #{m.number}</Badge>
            ))}
          </div>
        </Card>
      )}

      <Card
        className="mb-4 flex flex-col items-center gap-2 border-dashed p-6 text-center"
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => { e.preventDefault(); void upload(e.dataTransfer.files) }}
      >
        <Upload className="size-6 text-muted-foreground" aria-hidden />
        <p className="text-sm text-muted-foreground">Drop .cbz / .cbr files here (max 1 GiB each)</p>
        <input
          ref={fileInput} type="file" multiple accept=".cbz,.cbr" className="sr-only" aria-label="Choose comic files"
          onChange={(e) => { if (e.target.files) void upload(e.target.files); e.target.value = "" }}
        />
        <Button variant="outline" onClick={() => fileInput.current?.click()} className="min-h-11">Choose files</Button>
        {uploading.map((n) => (
          <div key={n} className="flex items-center gap-2 text-xs text-muted-foreground">
            <Loader2 className="size-3 animate-spin" /> Uploading {n}…
          </div>
        ))}
      </Card>

      {rows.length > 0 && (
        <Card className="mb-4 divide-y divide-border">
          {rows.map((r) => {
            const res = results.get(r.token)
            return (
              <div key={r.token} className="space-y-2 p-3 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium break-all">{r.filename}</span>
                  <Badge variant="outline">detected from {r.detected.source}</Badge>
                  {r.exists && <Badge variant="destructive">already in library</Badge>}
                  <span className="grow" />
                  {res ? (
                    <span className={cn("flex items-center gap-1 text-xs", res.status === "error" ? "text-destructive" : "text-muted-foreground")}>
                      {res.status === "done" ? <CheckCircle2 className="size-4 text-status-continuing" />
                        : res.status === "error" ? <XCircle className="size-4" />
                        : res.status === "skipped" ? null : <Loader2 className="size-4 animate-spin" />}
                      {res.status}{res.final ? ` → ${res.final}` : ""}{res.detail ? ` — ${res.detail}` : ""}
                    </span>
                  ) : (
                    <Button variant="ghost" size="icon" aria-label={`Remove ${r.filename}`} onClick={() => remove(r.token)}>
                      <Trash2 className="size-4" />
                    </Button>
                  )}
                </div>
                {!res && (
                  <div className="flex flex-wrap items-center gap-2">
                    <Select value={r.choice || undefined}
                      onValueChange={(v) => { patch(r.token, { choice: v }); refresh(r, v, r.number) }}>
                      <SelectTrigger className="h-9 w-[320px]" aria-label="Series"><SelectValue placeholder="Choose a series…" /></SelectTrigger>
                      <SelectContent>
                        {r.match.local.map((s) => (
                          <SelectItem key={`l${s.id}`} value={`local:${s.id}`}>{s.name} ({s.year ?? "?"}) · {s.publisher} · in library</SelectItem>
                        ))}
                        {r.metron.map((s) => (
                          <SelectItem key={`m${s.id}`} value={`metron:${s.id}`}>{s.name} ({s.year_began ?? "?"}) · {s.publisher ?? "?"} · Metron</SelectItem>
                        ))}
                        <SelectItem value="new">Create a new series…</SelectItem>
                      </SelectContent>
                    </Select>
                    <Select value="" onValueChange={(v) => pickLibrary(r, v)}>
                      <SelectTrigger className="h-9 w-[220px]" aria-label="Pick from library" disabled={!library.data?.length}>
                        <SelectValue placeholder="Pick from library…" />
                      </SelectTrigger>
                      <SelectContent>
                        {library.data?.map((s) => (
                          <SelectItem key={s.id} value={String(s.id)}>{s.series_name} ({s.year ?? "?"}) · {s.publisher}</SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                    <Input
                      className="h-9 w-24" aria-label="Issue number" value={r.number} placeholder="#"
                      onChange={(e) => patch(r.token, { number: e.target.value })}
                      onBlur={() => refresh(r, r.choice, r.number)}
                    />
                    <Button variant="outline" size="sm" className="min-h-9" onClick={() => void searchMetron(r)}>
                      <Search className="size-4" /> Search Metron
                    </Button>
                    {r.match.rate_limited && <span className="text-xs text-muted-foreground">Metron rate-limited — search manually</span>}
                    {r.exists && (
                      <label className="flex items-center gap-1.5 text-xs">
                        <Checkbox checked={r.overwrite} onCheckedChange={(v) => patch(r.token, { overwrite: v === true })} /> Overwrite
                      </label>
                    )}
                  </div>
                )}
                {!res && r.choice === "new" && (
                  <div className="flex flex-wrap gap-2">
                    <Input className="h-9 w-48" aria-label="Publisher" placeholder="Publisher" value={r.newSeries.publisher}
                      onChange={(e) => patch(r.token, { newSeries: { ...r.newSeries, publisher: e.target.value } })} />
                    <Input className="h-9 w-64" aria-label="Series name" placeholder="Series name" value={r.newSeries.name}
                      onChange={(e) => patch(r.token, { newSeries: { ...r.newSeries, name: e.target.value } })} />
                    <Input className="h-9 w-24" aria-label="Year" placeholder="Year" value={r.newSeries.year}
                      onChange={(e) => patch(r.token, { newSeries: { ...r.newSeries, year: e.target.value } })} />
                  </div>
                )}
                {!res && r.metadata && (
                  <p className="text-xs text-muted-foreground">
                    Metron: {r.metadata.title || "(no title)"}{r.metadata.store_date ? ` · ${r.metadata.store_date}` : ""}
                  </p>
                )}
              </div>
            )
          })}
        </Card>
      )}

      <div className="flex items-center gap-3">
        <Button onClick={() => void confirm()} disabled={ready.length === 0 || status.data?.running} className="min-h-11">
          Import {ready.length} file{ready.length === 1 ? "" : "s"}
        </Button>
        {status.data?.running && (
          <span className="flex items-center gap-1.5 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" /> Another import is still running…
          </span>
        )}
        {listId > 0 && <Link to={`/reading-lists/${listId}`} className="text-sm text-muted-foreground hover:underline">Back to the list</Link>}
      </div>
    </>
  )
}
