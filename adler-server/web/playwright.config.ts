import { defineConfig, devices } from "@playwright/test";

const port = Number(process.env.ADLER_TEST_PORT ?? "4173");
if (!Number.isInteger(port) || port < 1 || port > 65535) {
    throw new Error("ADLER_TEST_PORT must be a valid TCP port");
}
const baseURL = `http://127.0.0.1:${port}`;

export default defineConfig({
    testDir: "./tests",
    timeout: 20_000,
    expect: { timeout: 5_000 },
    webServer: {
        command: `npm run build && npm run preview -- --host 127.0.0.1 --port ${port} --strictPort`,
        url: baseURL,
        reuseExistingServer: false,
    },
    use: {
        baseURL,
        trace: "on-first-retry",
    },
    projects: [
        {
            name: "chromium",
            use: { ...devices["Desktop Chrome"] },
        },
    ],
});
