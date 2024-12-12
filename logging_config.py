import logging

def setup_logging(log_filename='application.log'):
    logging.basicConfig(
        filename=log_filename,
        level=logging.DEBUG,
        format='%(asctime)s - %(levelname)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S',
        encoding='utf-8'
    ) 

def get_logger(name):
    return logging.getLogger(name)
