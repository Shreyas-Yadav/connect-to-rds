# Use this code snippet in your app.
# If you need more information about configurations
# or implementing the sample code, visit the AWS docs:
# https://aws.amazon.com/developer/language/python/

import boto3
from botocore.exceptions import ClientError
import json
import sys
import os
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# PyMySQL is used for connecting to MySQL-compatible RDS instances
try:
    import pymysql
except Exception:
    pymysql = None

# sshtunnel is used for SSH tunneling through bastion host
try:
    from sshtunnel import SSHTunnelForwarder
except Exception:
    SSHTunnelForwarder = None

# Rich is used for beautiful table formatting
try:
    from rich.console import Console
    from rich.table import Table
except Exception:
    Console = None
    Table = None


def get_secret(secret_name="username-mysql-rds", region_name="us-east-1"):
    """Retrieve a secret from AWS Secrets Manager.

    If the secret is JSON, this returns a dict. Otherwise returns the raw string.
    """

    # Create a Secrets Manager client
    session = boto3.session.Session()
    client = session.client(
        service_name='secretsmanager',
        region_name=region_name
    )

    try:
        get_secret_value_response = client.get_secret_value(
            SecretId=secret_name
        )
    except ClientError as e:
        raise e

    secret = get_secret_value_response.get('SecretString')
    # Try to parse JSON secrets (common pattern storing host/username/password)
    try:
        return json.loads(secret)
    except Exception:
        return secret


def show_table_data(db_name: str, table_name: str, secret_name: str = "username-mysql-rds", region_name: str = "us-east-1", db_user: str = None, host: str = None, port: int = None, use_ssh_tunnel: bool = True):

    if pymysql is None:
        print("PyMySQL is not installed. Install with: pip install PyMySQL", file=sys.stderr)
        return

    if use_ssh_tunnel and SSHTunnelForwarder is None:
        print("sshtunnel is not installed. Install with: pip install sshtunnel", file=sys.stderr)
        print("Or set use_ssh_tunnel=False to connect directly", file=sys.stderr)
        return

    creds = get_secret(secret_name=secret_name, region_name=region_name)

    # Support simple secret formats (either JSON with connection fields or a raw password string)
    if isinstance(creds, str):
        # creds is the password string
        password = creds
        # Determine user/host/port from arguments or environment
        user = db_user or os.getenv('DB_USER')
        host = host or os.getenv('DB_HOST', 'localhost')
        port = int(port or os.getenv('DB_PORT', 3306))
        if not user:
            print("Secret is a raw password. Provide the DB user via the 'db_user' parameter or DB_USER environment variable.", file=sys.stderr)
            return
    else:
        # Extract connection details with sensible defaults from JSON secret
        host = host or creds.get('host') or creds.get('hostname') or 'localhost'
        user = db_user or creds.get('username') or creds.get('user') or creds.get('db_user')
        password = creds.get('password') or creds.get('pass')
        port = int(port or creds.get('port', 3306))

        if not user or not password:
            print("Missing 'username' or 'password' in secret. Found keys: {}".format(list(creds.keys())), file=sys.stderr)
            return

    # SSH Tunnel setup
    tunnel = None
    conn = None

    try:
        if use_ssh_tunnel:
            # Get SSH configuration from environment
            ssh_host = os.getenv('SSH_HOST')
            ssh_user = os.getenv('SSH_USER', 'ec2-user')
            ssh_port = int(os.getenv('SSH_PORT', 22))
            ssh_key_path = os.getenv('SSH_KEY_PATH')

            if not ssh_host or not ssh_key_path:
                print("SSH tunnel enabled but SSH_HOST or SSH_KEY_PATH not set in .env file", file=sys.stderr)
                return

            print(f"Opening SSH tunnel through {ssh_user}@{ssh_host}...")

            # Create SSH tunnel
            tunnel = SSHTunnelForwarder(
                (ssh_host, ssh_port),
                ssh_username=ssh_user,
                ssh_pkey=ssh_key_path,
                remote_bind_address=(host, port),
                local_bind_address=('127.0.0.1', 0)  # 0 = auto-assign free port
            )
            tunnel.start()

            # Connect to database through tunnel
            local_port = tunnel.local_bind_port
            print(f"SSH tunnel established. Local port: {local_port}")
            conn = pymysql.connect(
                host='127.0.0.1',
                port=local_port,
                user=user,
                password=password,
                db=db_name,
                cursorclass=pymysql.cursors.DictCursor
            )
        else:
            # Direct connection (no tunnel)
            conn = pymysql.connect(
                host=host,
                user=user,
                password=password,
                db=db_name,
                port=port,
                cursorclass=pymysql.cursors.DictCursor
            )

        # Query the database
        with conn.cursor() as cur:
            sql = f"SELECT * FROM `{table_name}`;"
            cur.execute(sql)
            rows = cur.fetchall()

            if not rows:
                print(f"Table '{table_name}' in database '{db_name}' is empty or returned no rows.")
                return

            # Use Rich for beautiful table formatting
            if Console and Table:
                # Create a Rich table
                table = Table(title=f"[bold cyan]{db_name}.{table_name}[/bold cyan]", show_header=True, header_style="bold magenta")

                # Add columns
                cols = list(rows[0].keys())
                for col in cols:
                    table.add_column(col, style="cyan", no_wrap=False)

                # Add rows
                for row in rows:
                    table.add_row(*[str(row.get(col)) for col in cols])

                # Print the table
                console = Console()
                console.print(table)
            else:
                # Fallback to simple tab-separated output
                cols = rows[0].keys()
                print("\t".join(cols))
                for r in rows:
                    print("\t".join(str(r.get(c)) for c in cols))

    except Exception as e:
        print(f"Error querying table '{table_name}' in database '{db_name}': {e}", file=sys.stderr)
    finally:
        # Clean up resources
        if conn:
            conn.close()
        if tunnel:
            tunnel.stop()
            print("SSH tunnel closed.")



if __name__ == "__main__":
    # Load configuration from environment variables
    db_name = os.getenv('DB_NAME', 'demo_db')
    table_name = os.getenv('TABLE_NAME', 'employee')
    secret_name = os.getenv('SECRET_NAME', 'username-mysql-rds')
    region_name = os.getenv('REGION_NAME', 'us-east-1')

    print(f"Connecting to database: {db_name}, table: {table_name}")
    show_table_data(db_name, table_name, secret_name=secret_name, region_name=region_name)



