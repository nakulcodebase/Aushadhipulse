export type Lang = "en" | "hi";

export interface Translations {
  appTitle: string;
  skipToContent: string;
  helpSop: string;
  themeLight: string;
  themeDark: string;
  logout: string;
  fixtureLabel: string;
  fixtureA: string;
  fixtureB: string;
  navFrontline: string;
  navCommand: string;
  navWorkbench: string;
  kpiCritical: string;
  kpiWastage: string;
  kpiPending: string;
  kpiSavings: string;
  viewAsTable: string;
  viewAsChart: string;
  verifyAudit: string;
  recompute: string;
  whatIfTitle: string;
  surgeLabel: string;
  delayLabel: string;
  runSimulation: string;
  approveStepUp: string;
  breakGlass: string;
  donorConfirm: string;
  dispatch: string;
  receive: string;
  printPdf: string;
  offlineLocked: string;
  offlineUnlocked: string;
  syncQueue: string;
  sessionWarningTitle: string;
  extendSession: string;
}

export const TRANSLATIONS: Record<Lang, Translations> = {
  en: {
    appTitle: "AushadhiPulse",
    skipToContent: "Skip to main content",
    helpSop: "Help & SOP Guide",
    themeLight: "Light Theme",
    themeDark: "Dark Theme",
    logout: "Sign Out",
    fixtureLabel: "Active Scenario Fixture",
    fixtureA: "Fixture A: Literal Problem Statement (5/100/20)",
    fixtureB: "Fixture B: Operational Multi-Batch & Relay",
    navFrontline: "Frontline Stock & Receiving",
    navCommand: "District Command Center",
    navWorkbench: "Approvals & What-If Workbench",
    kpiCritical: "Critical Stockout Series",
    kpiWastage: "Projected Expiry Wastage",
    kpiPending: "Pending Transfers",
    kpiSavings: "Transfer-Before-Buy Savings",
    viewAsTable: "View as Data Table",
    viewAsChart: "View as Chart",
    verifyAudit: "Verify Audit Chain",
    recompute: "Recompute Plan",
    whatIfTitle: "What-If Crisis Simulator",
    surgeLabel: "Outbreak Demand Surge (%)",
    delayLabel: "Supplier Lead-Time Delay (days)",
    runSimulation: "Simulate Crisis Impact",
    approveStepUp: "Review & Approve (Step-Up)",
    breakGlass: "Break-Glass Dual Override",
    donorConfirm: "Confirm Physical Batch",
    dispatch: "Dispatch Shipment",
    receive: "Receive Shipment",
    printPdf: "Gate Pass PDF",
    offlineLocked: "Offline Queue Locked (Idle / Re-auth required)",
    offlineUnlocked: "Offline Queue Unlocked (AES-256-GCM Protected)",
    syncQueue: "Sync Offline Events",
    sessionWarningTitle: "Session Expiring Soon",
    extendSession: "Extend Session"
  },
  hi: {
    appTitle: "औषधिपल्स (AushadhiPulse)",
    skipToContent: "मुख्य सामग्री पर जाएं",
    helpSop: "सहायता एवं SOP मार्गदर्शिका",
    themeLight: "लाइट थीम",
    themeDark: "डार्क थीम",
    logout: "लॉग आउट",
    fixtureLabel: "सक्रिय परिदृश्य फ़िक्स्चर",
    fixtureA: "फ़िक्स्चर A: मूल समस्या विवरण (5/100/20)",
    fixtureB: "फ़िक्स्चर B: संचालन मल्टी-बैच व रिले",
    navFrontline: "फ़्रंटलाइन स्टॉक व प्राप्ति",
    navCommand: "जिला कमांड सेंटर",
    navWorkbench: "अनुमोदन व व्हाट-इफ़ वर्कबेंच",
    kpiCritical: "गंभीर स्टॉक-आउट श्रृंखलाएं",
    kpiWastage: "अनुमानित एक्सपायरी बर्बादी",
    kpiPending: "लंबित स्थानांतरण",
    kpiSavings: "स्थानांतरण-पूर्व खरीद बचत",
    viewAsTable: "डेटा तालिका के रूप में देखें",
    viewAsChart: "चार्ट के रूप में देखें",
    verifyAudit: "ऑडिट श्रृंखला सत्यापित करें",
    recompute: "योजना पुनः गणना करें",
    whatIfTitle: "व्हाट-इफ़ संकट सिम्युलेटर",
    surgeLabel: "प्रकोप मांग वृद्धि (%)",
    delayLabel: "आपूर्ति लीड-टाइम विलंब (दिन)",
    runSimulation: "प्रभाव सिम्युलेट करें",
    approveStepUp: "समीक्षा एवं अनुमोदन (स्टेप-अप)",
    breakGlass: "ब्रेक-ग्लास दोहरा हस्ताक्षर",
    donorConfirm: "भौतिक बैच पुष्टि करें",
    dispatch: "प्रेषण करें (Dispatch)",
    receive: "खेप प्राप्त करें",
    printPdf: "गेट पास PDF",
    offlineLocked: "ऑफ़लाइन कतार लॉक है (पुनः लॉगिन आवश्यक)",
    offlineUnlocked: "ऑफ़लाइन कतार अनलॉक (AES-256-GCM सुरक्षित)",
    syncQueue: "ऑफ़लाइन रिकॉर्ड सिंक करें",
    sessionWarningTitle: "सत्र शीघ्र समाप्त होगा",
    extendSession: "सत्र बढ़ाएं"
  }
};
