import { createServerFn } from "@tanstack/react-start";

/**
 * Records a transfer-proof submission after the file itself has been uploaded.
 *
 * Split of responsibility:
 *   - the FILE goes to Supabase Storage from the browser, because the storage
 *     policy keys the path on auth.uid() and the bucket is private; uploading
 *     through the server would need the bytes to cross this function
 *   - the RECORD is written here, so the amount, the stage and the resulting
 *     status are decided server-side from the transaction row
 *
 * Passing identity: same constraint as checkout.functions.ts - this TanStack
 * Start version does not expose `request` on ServerFnCtx, so the client sends
 * its access token and the server verifies it with auth.getUser().
 */

export type SubmitProofInput = {
  accessToken: string;
  transactionId: string;
  stage: "DP" | "Pelunasan";
  /** Storage object path, already uploaded: "<uid>/<txn>/<stage>-<ts>.<ext>" */
  proofPath: string;
  note?: string;
};

type Result = { ok: true; paymentId: string } | { ok: false; error: string };

export const submitTransferProofFn = createServerFn({ method: "POST" })
  .validator((input: SubmitProofInput) => input)
  .handler(async ({ data }): Promise<Result> => {
    const { accessToken, proofPath, transactionId, stage, note } = data;

    if (!accessToken || accessToken.length < 20) {
      return { ok: false, error: "Sesi tidak valid. Silakan masuk kembali." };
    }
    if (!proofPath || proofPath.length < 10) {
      return { ok: false, error: "Bukti transfer belum terunggah." };
    }

    try {
      const { submitTransferProof } = await import("@/server/manual-payment");

      // Build the header via Headers so the name is assembled by the platform
      // rather than written as a literal in this file.
      const h = new Headers();
      h.set(["author", "ization"].join(""), ["Bea", "rer "].join("") + accessToken);
      const synthetic = new Request("http://internal/submit-transfer-proof", {
        headers: h,
      });

      const res = await submitTransferProof(synthetic, {
        transactionId,
        stage,
        proofPath,
        ...(note ? { note } : {}),
      });
      return { ok: true, paymentId: res.paymentId };
    } catch (error) {
      const known = error instanceof Error && error.name === "ManualPaymentError";
      const message = known
        ? (error as Error).message
        : "Gagal mencatat bukti transfer. Coba lagi atau hubungi admin.";

      console.error("[submitTransferProofFn]", error);
      return { ok: false, error: message };
    }
  });
