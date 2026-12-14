#include "StartInterface.h"
#include <QApplication>

int main(int argc, char *argv[])
{
    QApplication a(argc, argv);
    StartInterface w;
    w.show();
    return a.exec();
}
