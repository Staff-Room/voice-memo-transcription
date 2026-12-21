#!/usr/bin/env python3
"""
Voice Memo Server

HTTP server that provides endpoints for creating Notion pages via Apple Shortcuts.
Designed to work around iOS Voice Memos app limitations by providing programmatic
access to Notion page creation.
"""

import os
import sys
from datetime import datetime
from typing import Dict, Optional
from flask import Flask, request, jsonify, make_response
from dotenv import load_dotenv

# Add the current directory to the path so we can import our modules
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from notion_integration import NotionIntegrator
from ingest.routes import register_ingest_routes

# Load environment variables
load_dotenv()

_ROOT = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__, template_folder=os.path.join(_ROOT, "templates"))
app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024

_notion_integrator = None


def get_notion_integrator():
    """Build the Notion client on first use so ingest can boot without it."""
    global _notion_integrator
    if _notion_integrator is None:
        _notion_integrator = NotionIntegrator()
    return _notion_integrator


register_ingest_routes(app)


@app.route('/health', methods=['GET'])
def health_check():
    """Simple health check endpoint."""
    return jsonify({
        'status': 'healthy',
        'timestamp': datetime.now().isoformat(),
        'service': 'voice-memo-server'
    })

@app.route('/create-meeting-note', methods=['GET'])
def create_meeting_note():
    """
    Create a new Notion page for meeting notes.
    
    Query Parameters:
        - time: ISO timestamp (optional, defaults to now)
        - title: Custom title (optional, auto-generated if not provided)
        - duration_estimate: Expected duration in minutes (optional)
        - meeting_type: Type of meeting (optional)
    
    Headers:
        - Database-Name: Name/ID of the target Notion database (optional, uses default)
        - Authorization: Bearer token for authentication (optional)
    
    Returns:
        JSON response with page details and URL
    """
    try:
        # Extract parameters
        time_param = request.args.get('time')
        title_param = request.args.get('title')
        duration_estimate = request.args.get('duration_estimate')
        meeting_type = request.args.get('meeting_type', 'Meeting')
        
        # Extract headers
        database_name = request.headers.get('Database-Name', 'default')
        auth_header = request.headers.get('Authorization')
        
        # Parse time parameter
        if time_param:
            try:
                meeting_time = datetime.fromisoformat(time_param.replace('Z', '+00:00'))
            except ValueError:
                return jsonify({
                    'success': False,
                    'error': 'Invalid time format. Use ISO 8601 format (e.g., 2024-10-06T14:30:00)'
                }), 400
        else:
            meeting_time = datetime.now()
        
        # Generate title if not provided
        if not title_param:
            formatted_time = meeting_time.strftime('%b %d, %Y at %I:%M %p')
            title_param = f"{meeting_type} - {formatted_time}"
        
        # Create mock transcription and metadata for meeting note
        mock_transcription = {
            'full_text': f'Meeting notes placeholder - ready for content.\n\nCreated: {meeting_time.strftime("%B %d, %Y at %I:%M %p")}',
            'language': 'en',
            'model_used': 'meeting-template',
            'word_count': 8,
            'segments': []
        }
        
        mock_metadata = {
            'filename': f'{title_param}.meeting',
            'duration_seconds': str(int(duration_estimate) * 60) if duration_estimate else '0',
            'creation_date': meeting_time.isoformat(),
            'file_size': '0',
            'tags': f'{meeting_type}, Meeting Notes',
            'file_path': f'/Voice Memos/Meetings/{title_param}',
            'meeting_type': meeting_type,
            'duration_estimate': duration_estimate
        }
        
        # Create the Notion page
        result = get_notion_integrator().create_meeting_note_page(
            title_param, 
            meeting_time, 
            meeting_type,
            duration_estimate,
            mock_transcription,
            mock_metadata
        )
        
        if result['success']:
            response = make_response(jsonify({
                'success': True,
                'page_id': result['page_id'],
                'page_url': result['page_url'],
                'title': title_param,
                'meeting_time': meeting_time.isoformat(),
                'database_used': database_name
            }))
            # Add headers to help with ngrok and ensure proper JSON parsing
            response.headers['Content-Type'] = 'application/json'
            response.headers['ngrok-skip-browser-warning'] = 'true'
            return response
        else:
            response = make_response(jsonify({
                'success': False,
                'error': result.get('error', 'Failed to create Notion page')
            }), 500)
            response.headers['Content-Type'] = 'application/json'
            response.headers['ngrok-skip-browser-warning'] = 'true'
            return response
            
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

@app.route('/list-databases', methods=['GET'])
def list_databases():
    """
    List available Notion databases.
    
    Returns:
        JSON response with available databases
    """
    try:
        # For now, return the configured database
        database_id = get_notion_integrator().content_database_id
        
        if not database_id:
            return jsonify({
                'success': False,
                'error': 'No database configured. Set NOTION_DATABASE_ID environment variable.'
            }), 400
        
        # Test connection and get database info
        db_test = get_notion_integrator().test_database_connection()
        
        if db_test['success']:
            return jsonify({
                'success': True,
                'databases': [{
                    'id': database_id,
                    'name': db_test.get('database_title', 'Unknown'),
                    'properties': len(db_test.get('properties', {})),
                    'existing_pages': db_test.get('existing_pages', 0)
                }]
            })
        else:
            return jsonify({
                'success': False,
                'error': f'Database connection failed: {db_test.get("error", "Unknown error")}'
            }), 500
            
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

@app.route('/recent-pages', methods=['GET'])
def get_recent_pages():
    """
    Get recently created pages from the database.
    
    Query Parameters:
        - limit: Number of pages to return (default: 5, max: 20)
    
    Returns:
        JSON response with recent pages
    """
    try:
        limit = min(int(request.args.get('limit', 5)), 20)
        
        # Get the most recent page (extend this to get multiple pages if needed)
        recent_page = get_notion_integrator().get_most_recent_page()
        
        if recent_page:
            return jsonify({
                'success': True,
                'pages': [recent_page],
                'count': 1
            })
        else:
            return jsonify({
                'success': True,
                'pages': [],
                'count': 0
            })
            
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

def main():
    """Main entry point for the server."""
    
    # Configuration
    host = os.getenv('SERVER_HOST', '127.0.0.1')
    port = int(os.getenv('SERVER_PORT', 5000))
    debug = os.getenv('SERVER_DEBUG', 'False').lower() == 'true'
    
    print("=" * 60)
    print("🎙️  VOICE MEMO SERVER")
    print("=" * 60)
    print(f"🌐 Server starting on http://{host}:{port}")
    print(f"🔧 Debug mode: {debug}")
    print(f"📱 Apple Shortcuts endpoint: http://{host}:{port}/create-meeting-note")
    print(f"❤️  Health check: http://{host}:{port}/health")
    print("")
    
    # Test Notion connection on startup
    print("🧪 Testing Notion connection...")
    db_test = get_notion_integrator().test_database_connection()
    
    if db_test['success']:
        print(f"✅ Connected to Notion database: {db_test.get('database_title', 'Unknown')}")
    else:
        print(f"⚠️  Notion connection warning: {db_test.get('error', 'Unknown error')}")
        print("   Server will still start, but Notion operations may fail")
    
    print("")
    print("📋 Available endpoints:")
    print("   GET  /health               - Health check")
    print("   GET  /create-meeting-note  - Create meeting note page")
    print("   GET  /list-databases       - List available databases")
    print("   GET  /recent-pages         - Get recent pages")
    print("")
    print("🚀 Server ready! Press Ctrl+C to stop.")
    print("")
    
    try:
        app.run(host=host, port=port, debug=debug)
    except KeyboardInterrupt:
        print("\n👋 Server stopped by user.")
    except Exception as e:
        print(f"\n❌ Server error: {e}")
        return 1
    
    return 0

if __name__ == "__main__":
    exit(main())