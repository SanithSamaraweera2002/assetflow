import { z } from "zod";

export const attachment = z.object({
  id: z.string(),
  ticket_id: z.string(),
  filename: z.string(),
  content_type: z.string(),
  size_bytes: z.number(),
  sha256: z.string(),
  uploaded_by: z.string(),
  created_at: z.string(),
});
