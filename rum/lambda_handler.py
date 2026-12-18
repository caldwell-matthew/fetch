from rum import fetch_rum_errors_dataframe
from sql_writer import write_rum_errors


def lambda_handler(event, context):
    df = fetch_rum_errors_dataframe()
    return {"events_inserted": write_rum_errors(df)}
