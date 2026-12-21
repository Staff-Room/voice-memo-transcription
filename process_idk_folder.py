#!/usr/bin/env python3
"""
IDK Folder Voice Memo Processor

This script processes all voice memo files in the IDK folder and creates Notion pages.
"""

import os
import sys
import glob
from pathlib import Path
from typing import List, Dict

# Add the current directory to the path so we can import our modules
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from audio_processor import AudioFileProcessor
from transcriber import WhisperTranscriber
from notion_integration import NotionIntegrator


class IDKFolderProcessor:
    """Processor for IDK folder voice memos."""
    
    def __init__(self, whisper_model: str = "base"):
        """Initialize the processor."""
        self.audio_processor = AudioFileProcessor()
        self.transcriber = WhisperTranscriber(model_name=whisper_model)
        self.notion_integrator = NotionIntegrator()
        self.idk_folder = os.path.join(os.getcwd(), "IDK")
        
        print(f"IDK Folder Processor initialized")
        print(f"Monitoring folder: {self.idk_folder}")
    
    def find_audio_files_in_idk(self) -> List[str]:
        """Find all audio files in the IDK folder."""
        audio_extensions = ['*.m4a', '*.mp3', '*.wav', '*.aac', '*.mp4', '*.mov']
        audio_files = []
        
        for extension in audio_extensions:
            pattern = os.path.join(self.idk_folder, extension)
            files = glob.glob(pattern)
            audio_files.extend(files)
        
        return sorted(audio_files, key=os.path.getmtime, reverse=True)
    
    def process_all_files(self) -> Dict:
        """Process all audio files in the IDK folder."""
        print("=" * 60)
        print("🎙️  PROCESSING IDK FOLDER VOICE MEMOS")
        print("=" * 60)
        
        # Find all audio files
        audio_files = self.find_audio_files_in_idk()
        
        if not audio_files:
            print(f"❌ No audio files found in {self.idk_folder}")
            return {'success': False, 'error': 'No audio files found'}
        
        print(f"📂 Found {len(audio_files)} audio files to process")
        
        results = []
        successful = 0
        failed = 0
        
        for i, file_path in enumerate(audio_files, 1):
            filename = os.path.basename(file_path)
            print(f"\n🔄 Processing file {i}/{len(audio_files)}: {filename}")
            print("-" * 50)
            
            try:
                result = self.process_single_file(file_path)
                results.append(result)
                
                if result['success']:
                    successful += 1
                    print(f"✅ Successfully processed: {filename}")
                    if result.get('notion_page', {}).get('page_url'):
                        print(f"🌐 Notion page: {result['notion_page']['page_url']}")
                else:
                    failed += 1
                    print(f"❌ Failed to process: {filename} - {result.get('error', 'Unknown error')}")
                    
            except Exception as e:
                failed += 1
                error_result = {'success': False, 'error': str(e), 'file': file_path}
                results.append(error_result)
                print(f"❌ Error processing {filename}: {str(e)}")
        
        # Summary
        print("\n" + "=" * 60)
        print("📋 PROCESSING SUMMARY")
        print("=" * 60)
        print(f"📁 Total files: {len(audio_files)}")
        print(f"✅ Successful: {successful}")
        print(f"❌ Failed: {failed}")
        
        return {
            'success': True,
            'total_files': len(audio_files),
            'successful': successful,
            'failed': failed,
            'results': results
        }
    
    def process_single_file(self, file_path: str) -> Dict:
        """Process a single audio file."""
        try:
            # Extract metadata
            metadata = self.audio_processor.get_detailed_metadata(file_path)
            
            # Transcribe
            transcription_result = self.transcriber.transcribe_audio(file_path)
            if not transcription_result['success']:
                return transcription_result
            
            # Create Notion page with chunked content
            notion_result = self.create_notion_page_with_chunks(
                transcription_result['transcription'], 
                metadata,
                file_path
            )
            
            return {
                'success': True,
                'file': file_path,
                'metadata': metadata,
                'transcription': transcription_result,
                'notion_page': notion_result
            }
            
        except Exception as e:
            return {'success': False, 'error': str(e), 'file': file_path}
    
    def create_notion_page_with_chunks(self, transcription: Dict, metadata: Dict, file_path: str) -> Dict:
        """Create a Notion page with transcription content split into chunks."""
        # Get the full text
        full_text = transcription.get('full_text', '')
        
        # Split into chunks (roughly 1000 characters each)
        chunk_size = 1000
        chunks = []
        
        if full_text:
            for i in range(0, len(full_text), chunk_size):
                chunk = full_text[i:i + chunk_size]
                chunks.append(chunk)
        
        # Create the Notion page with chunked content
        filename = os.path.basename(file_path)
        
        # Build the page content with chunks
        page_content = []
        
        # Add metadata section
        page_content.append({
            "object": "block",
            "type": "heading_2",
            "heading_2": {
                "rich_text": [{"type": "text", "text": {"content": "📊 File Information"}}]
            }
        })
        
        # Add file details
        duration = metadata.get('duration_seconds', 'Unknown')
        file_size = metadata.get('file_size', 'Unknown')
        created_date = metadata.get('creation_date', 'Unknown')
        
        page_content.append({
            "object": "block",
            "type": "paragraph",
            "paragraph": {
                "rich_text": [
                    {"type": "text", "text": {"content": f"Filename: {filename}\n"}},
                    {"type": "text", "text": {"content": f"Duration: {duration} seconds\n"}},
                    {"type": "text", "text": {"content": f"File Size: {file_size}\n"}},
                    {"type": "text", "text": {"content": f"Created: {created_date}\n"}},
                    {"type": "text", "text": {"content": f"Word Count: {transcription.get('word_count', 0)}"}}
                ]
            }
        })
        
        # Add transcription heading
        page_content.append({
            "object": "block",
            "type": "heading_2", 
            "heading_2": {
                "rich_text": [{"type": "text", "text": {"content": "🎙️ Transcription"}}]
            }
        })
        
        # Add each chunk as a separate paragraph
        for i, chunk in enumerate(chunks, 1):
            page_content.append({
                "object": "block",
                "type": "paragraph",
                "paragraph": {
                    "rich_text": [{"type": "text", "text": {"content": chunk}}]
                }
            })
        
        # Create the page using the notion integrator
        try:
            # Use a modified version that accepts custom content
            result = self.notion_integrator.create_content_page(transcription, metadata)
            
            # If successful, try to update with our chunked content
            if result['success'] and result.get('page_id'):
                # Note: This would require extending the NotionIntegrator to support custom content
                # For now, we'll return the basic result
                pass
            
            return result
            
        except Exception as e:
            return {'success': False, 'error': str(e)}


def main():
    """Main entry point."""
    if len(sys.argv) > 1 and sys.argv[1] in ['-h', '--help']:
        print("Usage: python process_idk_folder.py [whisper_model]")
        print("  whisper_model: tiny, base, small, medium, large (default: base)")
        return
    
    # Get model from command line argument
    model = sys.argv[1] if len(sys.argv) > 1 else 'base'
    
    try:
        processor = IDKFolderProcessor(whisper_model=model)
        result = processor.process_all_files()
        
        if result['success']:
            return 0
        else:
            return 1
            
    except KeyboardInterrupt:
        print("\n\n❌ Processing cancelled by user.")
        return 1
    except Exception as e:
        print(f"\n❌ Unexpected error: {str(e)}")
        return 1


if __name__ == "__main__":
    exit(main())