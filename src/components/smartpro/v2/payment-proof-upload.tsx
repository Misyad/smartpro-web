import { useState } from "react";
import { Upload, CheckCircle2, AlertCircle } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { isBackendEnabled } from "@/lib/supabase-client";
import { uploadTransferProof, ProofUploadError } from "@/lib/smartpro-storage";
import { submitTransferProofFn } from "@/lib/payment-proof.functions";

/**
 * Upload a transfer receipt for an existing invoice.
 *
 * Two steps, in this order, because a stored file without a database row would
 * be an orphan and a row without a file would be an unverifiable claim:
 *
 *   1. upload the bytes to the private bucket (browser -> Supabase Storage,
 *      policy keys the path on auth.uid())
 *   2. post the resulting path to the server, which decides the amount and the
 *      new status from the transaction row
 *
 * If step 2 fails the file is left behind; that is preferable to the reverse,
 * and the admin review screen only ever looks at rows, so nothing is approved
 * on the strength of a file alone.
 */
export function PaymentProofUpload({
  open,
  onOpenChange,
  transactionId,
  stage,
  amountLabel,
  onDone,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  transactionId: string;
  stage: "DP" | "Pelunasan";
  amountLabel: string;
  onDone?: () => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);

  const reset = () => {
    setFile(null);
    setNote("");
    setError("");
    setDone(false);
    setBusy(false);
  };

  const submit = async () => {
    setError("");
    if (!file) {
      setError("Pilih foto atau PDF bukti transfer.");
      return;
    }

    setBusy(true);
    try {
      const { getBrowserClient } = await import("@/lib/supabase-client");
      const client = getBrowserClient();
      if (!client) {
        setError("Backend belum dikonfigurasi.");
        return;
      }
      const { data: sess } = await client.auth.getSession();
      const accessToken = sess.session?.access_token;
      if (!accessToken) {
        setError("Sesi berakhir. Silakan masuk kembali.");
        return;
      }

      // 1. bytes first
      const proofPath = await uploadTransferProof({ file, transactionId, stage });

      // 2. then the record
      const res = await submitTransferProofFn({
        data: {
          accessToken,
          transactionId,
          stage,
          proofPath,
          ...(note.trim() ? { note: note.trim() } : {}),
        },
      });

      if (!res.ok) {
        setError(res.error);
        return;
      }

      setDone(true);
      onDone?.();
    } catch (e) {
      if (e instanceof ProofUploadError) {
        setError(e.message);
      } else {
        setError("Gagal mengunggah bukti. Periksa koneksi lalu coba lagi.");
        console.error("[PaymentProofUpload]", e);
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        onOpenChange(o);
        if (!o) reset();
      }}
    >
      <DialogContent className="max-w-md">
        {done ? (
          <div className="py-4 text-center">
            <CheckCircle2 className="mx-auto size-10 text-success" />
            <DialogHeader>
              <DialogTitle className="mt-3 text-base">Bukti terkirim</DialogTitle>
            </DialogHeader>
            <p className="mt-1 text-xs text-muted-foreground">
              Menunggu persetujuan admin. Pembayaran belum dianggap lunas sampai admin
              memverifikasi.
            </p>
            <Button className="mt-4 w-full rounded-full" onClick={() => onOpenChange(false)}>
              Tutup
            </Button>
          </div>
        ) : (
          <>
            <DialogHeader>
              <DialogTitle className="text-base">
                Unggah bukti transfer — {stage === "DP" ? "DP" : "Pelunasan"}
              </DialogTitle>
            </DialogHeader>
            <p className="text-xs text-muted-foreground">
              Nominal yang harus ditransfer: <strong>{amountLabel}</strong>. Pastikan kode unik ikut
              terkirim.
            </p>

            <label className="mt-3 flex cursor-pointer items-center gap-2 border border-dashed border-border p-3 text-[11px]">
              <Upload className="size-4 shrink-0" />
              <span className="truncate">
                {file ? file.name : "Pilih file (JPG, PNG, WEBP, atau PDF — maks 5 MB)"}
              </span>
              <input
                type="file"
                accept="image/jpeg,image/png,image/webp,application/pdf"
                className="hidden"
                onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              />
            </label>

            <label className="mt-3 block text-[11px] font-semibold">
              Catatan (opsional)
              <textarea
                value={note}
                onChange={(e) => setNote(e.target.value)}
                rows={2}
                maxLength={300}
                className="mt-1 w-full border border-border bg-background p-2 text-[11px] font-normal"
                placeholder="mis. transfer dari rekening BCA a.n. Budi"
              />
            </label>

            {error && (
              <p
                role="alert"
                className="mt-3 flex items-start gap-1.5 border border-alert/30 bg-alert-soft p-2.5 text-[11px] font-semibold text-alert"
              >
                <AlertCircle className="mt-0.5 size-3.5 shrink-0" />
                {error}
              </p>
            )}

            {!isBackendEnabled() && (
              <p className="mt-3 border border-border bg-surface-soft p-2 text-[10px] text-muted-foreground">
                Mode demo: bukti tidak benar-benar diunggah karena backend belum dikonfigurasi.
              </p>
            )}

            <Button
              className="mt-4 w-full rounded-full"
              onClick={() => void submit()}
              disabled={busy || !isBackendEnabled()}
            >
              {busy ? "Mengunggah…" : "Kirim bukti"}
            </Button>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
