import type { CapacitorConfig } from "@capacitor/cli";

const webUrl = process.env.MYREHAB_WEB_URL?.trim();
if (webUrl && !webUrl.startsWith("https://")) {
  throw new Error("MYREHAB_WEB_URL must use HTTPS");
}

const config: CapacitorConfig = {
  appId: "uz.myrehab.app",
  appName: "MyRehab",
  webDir: "www",
  server: webUrl
    ? {
        url: webUrl,
        cleartext: false,
      }
    : undefined,
  android: {
    allowMixedContent: false,
  },
};

export default config;
