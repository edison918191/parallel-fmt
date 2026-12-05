#ifndef WRITER_H
#define WRITER_H
#include "scheduler.h"
int writer_next(Scheduler *scheduler, FILE *output);
int writer_drain(Scheduler *scheduler, FILE *output);
#endif
