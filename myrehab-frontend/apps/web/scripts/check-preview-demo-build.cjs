const { createLoader } = require('./support/tsx-harness.cjs');
const configured = process.env.NEXT_PUBLIC_PREVIEW_DEMO_ACCOUNTS;
if (configured) {
  const { configuredPreviewDemoAccounts } = createLoader().load('src/lib/preview-demo-accounts.ts');
  if (configuredPreviewDemoAccounts.length !== 7) {
    console.error('Refusing public demo credential build: require seven valid accounts and an explicit preview or local API destination.');
    process.exit(1);
  }
  console.log('Verified explicitly public seven-account preview build configuration.');
}
