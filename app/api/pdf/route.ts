import { NextRequest } from "next/server";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000";

function resolveTarget(target: string) {
  const base = API_BASE_URL.replace(/\/$/, "");
  return target.startsWith("http")
    ? target
    : `${base}${target.startsWith("/") ? target : `/${target}`}`;
}

export async function GET(request: NextRequest) {
  const target = request.nextUrl.searchParams.get("target");
  if (!target) {
    return new Response("Missing target query parameter.", { status: 400 });
  }

  const response = await fetch(resolveTarget(target), {
    cache: "no-store",
  });
  if (!response.ok) {
    return new Response(await response.text(), {
      status: response.status,
    });
  }

  const pdf = await response.arrayBuffer();
  return new Response(pdf, {
    status: 200,
    headers: {
      "Content-Type": "application/pdf",
      "Content-Disposition": "inline",
      "Cache-Control": "no-store",
    },
  });
}
