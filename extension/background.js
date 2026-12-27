// Open the side panel when the toolbar icon is clicked. That's all this file does.
chrome.sidePanel
  .setPanelBehavior({ openPanelOnActionClick: true })
  .catch((err) => console.error("setPanelBehavior failed:", err));
