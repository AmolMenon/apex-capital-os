"use client";

import { useState, useEffect, useRef } from "react";
import { useAuth } from "@/context/AuthContext";
import { ApiError, errorMessage } from "@/lib/apiClient";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Rocket, UploadCloud, Terminal } from "lucide-react";
import { DealsService } from "@/services/deals";

type StageStatus = "ok" | "skipped" | "failed";
interface LogLine { text: string; status?: StageStatus }

export default function OnboardingPage() {
  const router = useRouter();
  const { user, isLoading } = useAuth();
  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [companyName, setCompanyName] = useState("");
  const [raiseAmount, setRaiseAmount] = useState("");
  const [logs, setLogs] = useState<LogLine[]>([]);
  const [dealId, setDealId] = useState<number | null>(null);
  const [finished, setFinished] = useState(false);

  const hiddenFileInput = useRef<HTMLInputElement>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!isLoading && !user) router.replace("/login");
  }, [isLoading, user, router]);

  const handleCreateCompany = async () => {
    if (!companyName.trim()) return;
    setErrorMsg(null);
    try {
      const deal = await DealsService.createDeal({
        startup_name: companyName.trim(),
        description: raiseAmount.trim() ? `Raising ${raiseAmount.trim()}` : undefined,
      });
      setDealId(deal.id);
      setStep(2);
    } catch (e) {
      setErrorMsg(errorMessage(e, "Failed to create the deal. Please try again."));
    }
  };

  const handleUploadClick = () => {
    hiddenFileInput.current?.click();
  };

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (file && dealId) {
      await processUpload(file, dealId);
    }
  };

  const log = (line: LogLine) => setLogs((prev) => [...prev, line]);

  /**
   * Phase 0: each stage reports what really happened. Previously the "log"
   * lines were cosmetic, a failure after upload sent the user back to
   * re-upload (duplicating the document), and success navigated away blindly.
   */
  const processUpload = async (file: File, id: number) => {
    setErrorMsg(null);
    let documentId: number;
    try {
      const uploadRes = await DealsService.uploadDeck(id, file);
      documentId = uploadRes.document_id;
    } catch (e) {
      setErrorMsg(errorMessage(e, "Upload failed."));
      return;
    }
    setStep(3);
    setLogs([{ text: `Uploaded ${file.name}.`, status: "ok" }]);

    try {
      const res = await DealsService.extractClaims(id, documentId);
      log({ text: `Extracted ${res.extracted_claims} claims from ${res.chunks_processed} sections.`, status: "ok" });
    } catch (e) {
      const unavailable = e instanceof ApiError && e.code === "LLM_NOT_CONFIGURED";
      log({ text: `Claim extraction ${unavailable ? "skipped" : "failed"}: ${errorMessage(e)}`, status: unavailable ? "skipped" : "failed" });
      setFinished(true);
      return;
    }

    try {
      await DealsService.runInvestorReview(id);
      log({ text: "Review generated.", status: "ok" });
    } catch (e) {
      log({ text: `Review not generated: ${errorMessage(e)}`, status: "failed" });
    }
    setFinished(true);
  };

  return (
    <div className="min-h-screen bg-background flex flex-col items-center justify-center p-6">
      <div className="w-full max-w-xl">
        
        {step === 1 && (
          <div className="space-y-8 animate-in fade-in zoom-in duration-500">
            <div className="flex flex-col items-center text-center space-y-4">
              <div className="w-16 h-16 rounded-2xl bg-primary/20 flex items-center justify-center text-primary mb-4">
                <Rocket className="w-8 h-8" />
              </div>
              <h1 className="text-3xl font-extrabold tracking-tight">New deal</h1>
              <p className="text-muted-foreground text-lg">Create a deal and upload the company&apos;s pitch deck.</p>
            </div>
            
            <div className="space-y-4 bg-card p-8 rounded-xl border border-border/50 shadow-sm">
              <div className="space-y-2">
                <label htmlFor="company-name" className="text-sm font-medium text-foreground">Company name</label>
                <Input 
                  id="company-name"
                  placeholder="Company name" 
                  value={companyName}
                  onChange={e => setCompanyName(e.target.value)}
                  className="bg-background"
                />
              </div>
              <div className="space-y-2">
                <label htmlFor="raise-amount" className="text-sm font-medium text-foreground">Round size (optional)</label>
                <Input 
                  id="raise-amount"
                  placeholder="e.g. $2M" 
                  value={raiseAmount}
                  onChange={e => setRaiseAmount(e.target.value)}
                  className="bg-background"
                />
              </div>
              <Button 
                className="w-full mt-4" 
                size="lg"
                disabled={!companyName}
                onClick={handleCreateCompany}
              >
                Continue
              </Button>
              {errorMsg && (
                <div className="mt-4 p-3 rounded bg-destructive/10 text-destructive text-sm border border-destructive/20 text-center">
                  {errorMsg}
                </div>
              )}
            </div>
          </div>
        )}

        {step === 2 && (
          <div className="space-y-8 animate-in slide-in-from-right-8 duration-500">
            <div className="text-center space-y-2">
              <h2 className="text-3xl font-bold tracking-tight">Upload the pitch deck</h2>
              <p className="text-muted-foreground">Claims will be extracted with their source text, if a language model is configured.</p>
            </div>
            
            <div 
              role="button"
              tabIndex={0}
              onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") handleUploadClick(); }}
              onClick={handleUploadClick}
              className="border-2 border-dashed border-border hover:border-primary/50 hover:bg-primary/5 transition-colors cursor-pointer rounded-xl p-16 flex flex-col items-center justify-center text-center space-y-4"
            >
              <input 
                type="file" 
                ref={hiddenFileInput} 
                onChange={handleFileChange} 
                style={{ display: "none" }} 
                accept=".pdf,.txt,.md"
              />
              <div className="w-16 h-16 rounded-full bg-secondary flex items-center justify-center text-muted-foreground">
                <UploadCloud className="w-8 h-8" />
              </div>
              <div>
                <p className="font-medium text-lg">Click to upload</p>
                <p className="text-sm text-muted-foreground">PDF, TXT or MD (max 25 MB)</p>
              </div>
            </div>
            {errorMsg && (
              <div className="mt-4 p-4 rounded bg-destructive/10 text-destructive text-sm border border-destructive/20">
                <div className="font-bold mb-1">Upload Failed</div>
                <p>{errorMsg}</p>
                <Button variant="outline" size="sm" className="mt-3 text-foreground" onClick={() => setErrorMsg(null)}>
                  Retry
                </Button>
              </div>
            )}
          </div>
        )}

        {step === 3 && (
          <div className="w-full max-w-2xl mx-auto space-y-6">
            <div className="flex items-center gap-3 mb-4">
              <Terminal className="w-6 h-6 text-primary" aria-hidden="true" />
              <h2 className="text-xl font-bold tracking-tight">{finished ? "Processing finished" : "Processing…"}</h2>
            </div>
            <ul aria-live="polite" className="bg-card border border-border rounded-lg p-6 text-sm space-y-3">
              {logs.map((line, i) => (
                <li key={i} className={line.status === "failed" ? "text-red-400" : line.status === "skipped" ? "text-amber-400" : "text-muted-foreground"}>
                  {line.text}
                </li>
              ))}
              {!finished && <li className="animate-pulse text-muted-foreground">Working…</li>}
            </ul>
            {finished && dealId && (
              <Button onClick={() => router.push(`/dashboard/deals/${dealId}`)}>Open deal</Button>
            )}
          </div>
        )}


      </div>
    </div>
  );
}
