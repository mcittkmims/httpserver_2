import socket
import os
import sys
import urllib.parse
import mimetypes
from pathlib import Path
import threading
from concurrent.futures import ThreadPoolExecutor
import time
import random

# Thread-safe request counter
# Key: relative file path from server root (e.g., "images/pic.png"); Value: int count
request_counts = {}
request_counts_lock = threading.Lock()

# Rate limiting data structures
# Key: client IP address; Value: list of timestamps (Unix time) of recent requests
client_requests = {}
client_requests_lock = threading.Lock()

# Rate limiting configuration
RATE_LIMIT_REQUESTS = 5  # Maximum requests per time window
RATE_LIMIT_WINDOW = 1.0  # Time window in seconds

def is_rate_limited(client_ip: str) -> bool:
    """Check if a client IP has exceeded the rate limit.
    
    Uses a sliding window approach: keeps track of request timestamps
    and only allows RATE_LIMIT_REQUESTS within RATE_LIMIT_WINDOW seconds.
    
    Returns:
        True if the client should be rate limited (blocked), False otherwise.
    """
    global client_requests
    current_time = time.time()
    
    with client_requests_lock:
        # Get the list of timestamps for this client
        if client_ip not in client_requests:
            client_requests[client_ip] = []
        
        timestamps = client_requests[client_ip]
        
        # Remove timestamps outside the current window (older than RATE_LIMIT_WINDOW seconds)
        cutoff_time = current_time - RATE_LIMIT_WINDOW
        timestamps[:] = [ts for ts in timestamps if ts > cutoff_time]
        
        # Check if client has exceeded the rate limit
        if len(timestamps) >= RATE_LIMIT_REQUESTS:
            # Still add timestamp so continued spam keeps them blocked
            timestamps.append(current_time)
            return True
        
        # Add current request timestamp
        timestamps.append(current_time)
        return False

def increment_request_count(rel_path: str):
    """Thread-safe increment of the request counter.
    
    Uses a lock to ensure atomic read-modify-write operation.
    """
    global request_counts
    with request_counts_lock:
        current = request_counts.get(rel_path, 0)
        # time.sleep(0.5)  # Sleep still here to demonstrate that lock prevents races
        request_counts[rel_path] = current + 1


def get_file_icon(filename):
    ext = Path(filename).suffix.lower()
    
    icon_map = {
        '.html': '[H]', '.htm': '[H]',
        '.pdf': '[P]',
        '.png': '[I]', '.jpg': '[I]', '.jpeg': '[I]', '.gif': '[I]', '.bmp': '[I]',
        '.txt': '[T]', '.log': '[T]', '.md': '[T]',
        '.zip': '[Z]', '.rar': '[Z]', '.tar': '[Z]', '.gz': '[Z]'
    }
    
    return icon_map.get(ext, '[F]')


def format_file_size(size):
    if size < 1024:
        return f"{size} B"
    elif size < 1048576:
        return f"{size // 1024} KB"
    else:
        return f"{size // 1048576} MB"


def render_template(template_path, context):
    with open(template_path, 'r') as f:
        template = f.read()
    
    lines = template.split('\n')
    result_lines = []
    skip_until_endif = False
    
    for line in lines:
        if 'th:if=' in line and 'show_parent' in line:
            # Check if show_parent is True in context
            if not context.get('show_parent', False):
                skip_until_endif = True
                continue  # Skip this line and start skipping until end
            else:
                # Remove th:if attribute from the line and include it
                line = line.replace(' th:if="${show_parent}"', '')
                result_lines.append(line)
        elif skip_until_endif and '<!--end th:if-->' in line:
            skip_until_endif = False
            continue  # Skip the end comment too
        elif skip_until_endif:
            continue  # Skip all lines until we find the end
        else:
            result_lines.append(line)
    
    # Now join back and do variable replacement
    template = '\n'.join(result_lines)
    
    # Replace context variables AFTER handling conditionals
    for key, value in context.items():
        template = template.replace(f"${{{key}}}", str(value))
    
    return template

def generate_file_items_html(items):
    if not items:
        return '<div class="empty">[DIRECTORY IS EMPTY]</div>'
    
    html = ""
    for item in items:
        css_class = ' class="directory"' if item['is_directory'] else ''
        html += f'''
        <div class="file-item">
            <div class="file-icon">{item['icon']}</div>
            <div class="file-name">
                <a href="{item['href']}"{css_class}>{item['name']}</a>
            </div>
            <div class="file-size">{item['size']} | reqs: {item.get('count', '-')}</div>
        </div>'''
    
    return html


def generate_directory_listing(dir_path, relative_path):
    # Normalize display path
    display_path = '/' if not relative_path else f"/{relative_path.strip('/')}"
    
    files = []
    directories = []
    
    try:
        for item in sorted(Path(dir_path).iterdir()):
            if item.name.startswith('.'):
                continue
                
            if item.is_dir():
                # Compute relative path key for this directory to look up counts
                if relative_path and relative_path.strip('/'):
                    rel_key = f"{relative_path.strip('/')}/{item.name}"
                else:
                    rel_key = item.name
                with request_counts_lock:
                    count = request_counts.get(rel_key, 0)
                directories.append({
                    'name': item.name,
                    'href': f"{item.name}/",
                    'icon': '[D]',
                    'size': '-',
                    'is_directory': True,
                    'count': count
                })
            else:
                # Compute relative path key for this file to look up counts
                if relative_path and relative_path.strip('/'):
                    rel_key = f"{relative_path.strip('/')}/{item.name}"
                else:
                    rel_key = item.name
                with request_counts_lock:
                    count = request_counts.get(rel_key, 0)
                files.append({
                    'name': item.name,
                    'href': item.name,
                    'icon': get_file_icon(item.name),
                    'size': format_file_size(item.stat().st_size),
                    'is_directory': False,
                    'count': count
                })
    except PermissionError:
        return render_template('error.html', {
            'error_message': 'Permission Denied',
            'path': display_path
        })
    
    all_items = directories + files
    
    # Generate file items HTML
    file_items_html = generate_file_items_html(all_items)
    
    # Only show parent if we have a non-empty relative path
    show_parent = bool(relative_path and relative_path.strip('/'))
    
    context = {
        'path': display_path,
        'file_items': file_items_html,
        'show_parent': show_parent
    }
    
    return render_template('directory.html', context)


def send_response(client_socket, status_code, status_text, content_type, content):
    if isinstance(content, str):
        content = content.encode('utf-8')
    
    header = (
        f"HTTP/1.1 {status_code} {status_text}\r\n"
        f"Content-Type: {content_type}\r\n"
        f"Content-Length: {len(content)}\r\n"
        f"Connection: close\r\n"
        f"\r\n"
    ).encode('utf-8')
    
    client_socket.send(header + content)


def send_error_response(client_socket, status_code, status_text, error_message=None, path=None):
    if error_message is None:
        error_message = 'THE REQUESTED RESOURCE DOES NOT EXIST'
    if path is None:
        path = 'FILE NOT FOUND'
    
    html_content = render_template('error.html', {
        'error_message': error_message,
        'path': path
    })
    send_response(client_socket, status_code, status_text, "text/html", html_content)


def serve_file(client_socket, file_path):
    try:
        with open(file_path, 'rb') as file:
            content = file.read()
        
        # Determine content type
        content_type, _ = mimetypes.guess_type(str(file_path))
        if not content_type:
            content_type = 'application/octet-stream'
        
        send_response(client_socket, 200, "OK", content_type, content)
        
    except IOError:
        send_error_response(client_socket, 404, "Not Found")


def handle_request(client_socket, path, serve_dir):
    # Construct full file path
    if path.startswith('/'):
        path = path[1:]  # Remove leading slash
    
    full_path = Path(serve_dir) / path
    
    try:
        # Resolve path and check if it's within serve directory (security check)
        full_path = full_path.resolve()
        serve_dir_resolved = Path(serve_dir).resolve()
        if not str(full_path).startswith(str(serve_dir_resolved)):
            send_error_response(client_socket, 403, "Forbidden")
            return
    except OSError:
        send_error_response(client_socket, 404, "Not Found")
        return
    
    if full_path.is_dir():
        # Increment counter for directory access
        rel_key = path.strip('/')
        if rel_key:  # Only count directories with a non-empty relative path
            increment_request_count(rel_key)
        # Generate directory listing
        html_content = generate_directory_listing(full_path, path)
        send_response(client_socket, 200, "OK", "text/html", html_content)
    elif full_path.is_file():
        # Serve file (increment access counter with thread-safe operation)
        rel_key = path.strip('/')
        if rel_key:  # Only count files with a non-empty relative path
            increment_request_count(rel_key)
        serve_file(client_socket, full_path)
    else:
        send_error_response(client_socket, 404, "Not Found")


def handle_client(client_socket, client_address, serve_dir):
    try:
        # Extract client IP address
        client_ip = client_address[0]
        
        # Check rate limit BEFORE processing the request
        if is_rate_limited(client_ip):
            print(f"Rate limit exceeded for {client_ip}")
            # Send custom 429 rate limit page
            html_content = render_template('ratelimit.html', {
                'client_ip': client_ip,
                'rate_limit': str(RATE_LIMIT_REQUESTS),
                'time_window': str(RATE_LIMIT_WINDOW)
            })
            send_response(client_socket, 429, "Too Many Requests", "text/html", html_content)
            return
        
        # Receive request data
        request_data = client_socket.recv(4096).decode('utf-8', errors='ignore')
        
        if not request_data:
            return
            
        # Parse the request
        request_lines = request_data.split('\r\n')
        if not request_lines:
            return
            
        request_line = request_lines[0]
        
        # Parse HTTP method and path
        try:
            method, path, version = request_line.split(' ', 2)
        except ValueError:
            send_error_response(client_socket, 400, "Bad Request")
            return
        
        if method != 'GET':
            send_error_response(client_socket, 405, "Method Not Allowed")
            return
        
        # URL decode the path
        path = urllib.parse.unquote(path)
        
        # Remove query parameters
        if '?' in path:
            path = path.split('?')[0]
        
        # Handle the request
        handle_request(client_socket, path, serve_dir)
        
    except Exception as e:
        print(f"Error handling client {client_address}: {e}")
        send_error_response(client_socket, 500, "Internal Server Error")
    finally:
        client_socket.close()


def start_server(serve_dir, port=6969, max_workers=10):
    server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    
    try:
        server_socket.bind(('', port))
        server_socket.listen(100)
        
        print(f"Serving files from: {Path(serve_dir).resolve()}")
        print(f"Server running on port {port}")
        print(f"Thread pool size: {max_workers} workers")
        print("Press Ctrl+C to stop the server")
        
        # Create a thread pool for handling client connections
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            while True:
                try:
                    client_socket, client_address = server_socket.accept()
                    # Submit the client handling task to the thread pool
                    executor.submit(handle_client, client_socket, client_address, serve_dir)
                except KeyboardInterrupt:
                    break
                
    except Exception as e:
        print(f"Server error: {e}")
    finally:
        server_socket.close()


def main():
    if len(sys.argv) < 2:
        print("Usage: python server.py <directory_to_serve> [port] [max_workers]")
        sys.exit(1)
    
    serve_dir = sys.argv[1]
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 6969
    max_workers = int(sys.argv[3]) if len(sys.argv) > 3 else 10
    
    if not os.path.isdir(serve_dir):
        print("Error: Directory does not exist.")
        sys.exit(1)
    
    try:
        start_server(serve_dir, port, max_workers)
    except KeyboardInterrupt:
        print("\nServer stopped.")


if __name__ == "__main__":
    main()