import logging
import os

def setup_logging(log_filename: str):
    log_dir = "log"
    if not os.path.exists(log_dir):
        os.makedirs(log_dir)
    full_path = os.path.join(log_dir, log_filename)

    logging.basicConfig(
        filename=full_path,
        level=logging.DEBUG,
        format='%(asctime)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S',
        encoding='utf-8'
    )

def get_logger(name):
    return logging.getLogger(name)
