declare global {
  interface Window {
    pywebview?: {
      api?: {
        copy_text?: (text: string) => Promise<boolean>;
      };
    };
  }
}

function legacyCopy(text: string): boolean {
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.top = "-1000px";
  textarea.style.opacity = "0";
  document.body.appendChild(textarea);
  textarea.focus();
  textarea.select();
  try {
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    textarea.remove();
  }
}

export async function copyText(text: string): Promise<boolean> {
  const desktopApi = window.pywebview?.api;
  if (desktopApi?.copy_text) {
    try {
      if (await desktopApi.copy_text(text)) return true;
    } catch {
      // Fall through to the browser strategies.
    }
  }

  const isDesktop = /QtWebEngine/i.test(navigator.userAgent);
  if (!isDesktop && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Fall back to the legacy selection path.
    }
  }

  return legacyCopy(text);
}
