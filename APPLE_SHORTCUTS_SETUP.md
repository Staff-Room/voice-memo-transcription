# Apple Shortcuts Integration Setup

This guide shows you how to create an Apple Shortcut that works with your Voice Memo Server to automatically create Notion meeting notes.

## Prerequisites

1. **Voice Memo Server Running**: Make sure your voice memo server is running:
   ```bash
   python voice_memo_server.py
   ```
   
2. **Notion Integration**: Ensure your `.env` file has valid `NOTION_TOKEN` and `NOTION_DATABASE_ID`

3. **Network Access**: Your iPhone and computer should be on the same network (or use ngrok for external access)

## Server Setup

### 1. Start the Server

```bash
# Navigate to your project directory
cd /path/to/voice-memo-transcription

# Activate virtual environment
source venv/bin/activate

# Start the server
python voice_memo_server.py
```

The server will start on `http://127.0.0.1:5000` by default.

### 2. Test the Endpoint

Test that the server is working:

```bash
curl "http://127.0.0.1:5000/create-meeting-note?title=Test%20Meeting&time=2024-10-06T14:30:00"
```

## Apple Shortcuts Setup

### Method 1: Quick Setup (Recommended)

1. **Open Shortcuts App** on your iPhone
2. **Tap "+" to create new shortcut**
3. **Add the following actions in order:**

#### Action 1: Ask for Input
- **Action**: "Ask for Input"
- **Input Type**: Text
- **Prompt**: "Meeting title (optional)"
- **Default Answer**: Leave blank
- **Allow Multiple Lines**: No

#### Action 2: Text (for current time)
- **Action**: "Text"
- **Text**: Current date and time will be automatically inserted
- **Use**: Insert "Current Date" variable and format as ISO 8601

#### Action 3: Get Contents of URL
- **Action**: "Get Contents of URL"
- **URL**: `http://YOUR_COMPUTER_IP:5000/create-meeting-note`
- **Method**: GET
- **Headers**: 
  - `Database-Name`: `content` (or your database identifier)
- **Request Body**: Leave empty

#### Action 4: Get Value for Key
- **Action**: "Get Value for Key"
- **Dictionary**: Contents of URL (from previous action)
- **Key**: `page_url`

#### Action 5: Open URLs
- **Action**: "Open URLs"
- **URLs**: Value for "page_url" (from previous action)

### Method 2: Advanced Setup with Parameters

For more control, modify the URL in Action 3:

```
http://YOUR_COMPUTER_IP:5000/create-meeting-note?title=PROVIDED_TEXT&time=CURRENT_DATE&meeting_type=Meeting&duration_estimate=30
```

Replace:
- `YOUR_COMPUTER_IP`: Your computer's IP address (find with `ifconfig` or `ipconfig`)
- `PROVIDED_TEXT`: Use the "Provided Input" variable from Action 1
- `CURRENT_DATE`: Use "Current Date" formatted as ISO 8601

## Finding Your Computer's IP Address

### macOS/Linux:
```bash
ifconfig | grep "inet " | grep -v 127.0.0.1
```

### Windows:
```cmd
ipconfig | findstr "IPv4"
```

Look for an address like `192.168.1.100` or `10.0.0.50`.

## Shortcut Configuration Examples

### Example 1: Simple Meeting Note
**URL**: `http://192.168.1.100:5000/create-meeting-note`

This creates a meeting note with auto-generated title and current time.

### Example 2: Custom Meeting with Duration
**URL**: `http://192.168.1.100:5000/create-meeting-note?title=Team%20Standup&duration_estimate=15&meeting_type=Standup`

### Example 3: Scheduled Meeting
**URL**: `http://192.168.1.100:5000/create-meeting-note?title=Client%20Call&time=2024-10-06T15:30:00&duration_estimate=60&meeting_type=Client%20Call`

## Voice Memo Integration Workflow

### Option A: Manual Trigger
1. Record voice memo in Voice Memos app
2. Run your Apple Shortcut
3. Notion page opens automatically
4. Manually add transcription content later

### Option B: Automation Trigger
1. **Set up automation**: Settings > Shortcuts > Automation > Create Personal Automation
2. **Trigger**: When Voice Memos app is opened/closed
3. **Action**: Run your meeting note shortcut
4. **Result**: Automatic page creation when you use Voice Memos

### Option C: Home Screen Widget
1. Add your shortcut to home screen
2. Single tap creates meeting note and opens it
3. Perfect for quick note-taking

## Troubleshooting

### Common Issues

**1. "Cannot Connect to Server"**
- Check that the server is running: `python voice_memo_server.py`
- Verify IP address is correct
- Ensure iPhone and computer are on same network

**2. "Invalid Response"**
- Check server logs for errors
- Verify Notion credentials in `.env` file
- Test endpoint with curl first

**3. "Page Not Opening"**
- Check that "Open URLs" action is using the correct variable
- Verify Notion page was created successfully
- Check server response includes valid `page_url`

### Testing Steps

1. **Test Server Health**:
   ```bash
   curl http://YOUR_IP:5000/health
   ```

2. **Test Meeting Note Creation**:
   ```bash
   curl "http://YOUR_IP:5000/create-meeting-note?title=Test"
   ```

3. **Check Notion Database**: Verify pages are being created in your Notion database

## Advanced Features

### Multiple Databases
Add different shortcuts for different databases:
- Header: `Database-Name: work`
- Header: `Database-Name: personal`

### Authentication (Optional)
If you set `SERVER_AUTH_TOKEN` in your `.env`:
- Header: `Authorization: Bearer YOUR_TOKEN`

### External Access (Using ngrok)
For access outside your local network:

1. Install ngrok: `brew install ngrok` (macOS)
2. Run: `ngrok http 5000`
3. Use the https URL ngrok provides in your shortcut

## Integration with Voice Memos Workflow

### Complete Workflow:
1. **Record**: Use Voice Memos app to record
2. **Trigger**: Run Apple Shortcut (manual or automated)
3. **Create**: Notion page created with meeting template
4. **Open**: Page opens automatically in Notion
5. **Fill**: Add your voice memo transcription to the structured template

This bypasses the iOS limitation of not being able to access Voice Memos files directly, while still providing a seamless workflow for note organization.