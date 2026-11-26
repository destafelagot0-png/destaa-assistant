/**
 * Google Apps Script: logs leads and unanswered questions from the
 * destaa.com assistant into this Google Sheet.
 *
 * Setup (once):
 *  1. Create a Google Sheet, e.g. "destaa.com Assistant Log".
 *  2. Extensions > Apps Script. Paste this whole file, replacing what's there.
 *  3. Change SECRET below to any long random string. Save.
 *  4. Deploy > New deployment > type "Web app".
 *       Execute as: Me      Who has access: Anyone
 *  5. Copy the web-app URL  -> SHEET_WEBHOOK_URL on Render
 *     Copy the SECRET value -> SHEET_WEBHOOK_SECRET on Render
 */

const SECRET = 'CHANGE-ME-to-a-long-random-string';

function doPost(e) {
  const data = JSON.parse(e.postData.contents || '{}');
  if (data.secret !== SECRET) {
    return ContentService.createTextOutput('forbidden');
  }
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const tabName = data.kind === 'lead' ? 'Leads' : 'Unanswered Questions';
  let sheet = ss.getSheetByName(tabName);
  if (!sheet) {
    sheet = ss.insertSheet(tabName);
    sheet.appendRow(data.kind === 'lead'
      ? ['Timestamp (UTC)', 'Name', 'Email', 'Notes']
      : ['Timestamp (UTC)', 'Question']);
  }
  sheet.appendRow(data.kind === 'lead'
    ? [data.timestamp, data.name, data.email, data.notes]
    : [data.timestamp, data.question]);
  return ContentService.createTextOutput('ok');
}
