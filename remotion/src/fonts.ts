import { useEffect, useState } from "react";
import { continueRender, delayRender } from "remotion";

import "@fontsource/dela-gothic-one/400.css";
import "@fontsource/m-plus-rounded-1c/500.css";
import "@fontsource/m-plus-rounded-1c/700.css";
import "@fontsource/m-plus-rounded-1c/800.css";
import "@fontsource/m-plus-rounded-1c/900.css";
import "@fontsource/zen-maru-gothic/500.css";
import "@fontsource/zen-maru-gothic/700.css";
import "@fontsource/zen-maru-gothic/900.css";
import "@fontsource/noto-sans-jp/400.css";
import "@fontsource/noto-sans-jp/500.css";
import "@fontsource/noto-sans-jp/700.css";
import "@fontsource/noto-sans-jp/900.css";

/**
 * Wait for bundled Fontsource WOFF2 faces to finish loading before Remotion captures frames.
 * Includes a 4000ms safety timeout so headless renders can never hang.
 */
export function useEnsureFontsLoaded(): boolean {
  const [ready, setReady] = useState(false);
  const [handle] = useState(() => delayRender("load-pop-fonts"));

  useEffect(() => {
    let cancelled = false;
    const finish = () => {
      if (cancelled) return;
      cancelled = true;
      setReady(true);
      continueRender(handle);
    };

    const timer = window.setTimeout(finish, 4000);

    const fontSet = typeof document !== "undefined" ? document.fonts : undefined;
    if (!fontSet) {
      window.clearTimeout(timer);
      finish();
      return () => {
        cancelled = true;
      };
    }

    const preloadChecks = [
      fontSet.load('900 42px "M PLUS Rounded 1c"', "あいう越後平野信濃川1234567890"),
      fontSet.load('800 68px "M PLUS Rounded 1c"', "なぜ平地なき急斜面に都市"),
      fontSet.load('900 32px "Zen Maru Gothic"', "あいう都道府県神社数"),
      fontSet.load('400 72px "Dela Gothic One"', "なぜ海抜ゼロメートル"),
      fontSet.load('700 22px "Noto Sans JP"', "出典国土地理院"),
      fontSet.load('900 96px "Noto Sans JP"', "長崎40万人都市上越新幹線高台家賃雪壁十勝独立"),
    ];

    Promise.allSettled([...preloadChecks, fontSet.ready]).then(() => {
      window.clearTimeout(timer);
      finish();
    });

    return () => {
      window.clearTimeout(timer);
      if (!cancelled) {
        cancelled = true;
        continueRender(handle);
      }
    };
  }, [handle]);

  return ready;
}
